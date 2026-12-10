#!/usr/bin/env python3
"""Fetch the ONS lookups, population and boundaries for Community Safety Partnerships (CSPs).

A CSP is made up of whole local authority districts (most CSPs are a single district) and
sits inside one police force area. Crimes on data.police.uk carry the 2021 LSOA (small
area) they happened in, so each crime can be placed in a CSP with two ONS lookups:
LSOA -> local authority district -> CSP.

Writes:
  csp_lookup.json    (next to this script) LSOA code -> CSP, read by build_from_archive.py
                     when it builds the CSP crime data (csp_data.json).
  <out>/csps.json    The 314 CSPs in England and Wales: name, police force, the local
                     authorities in each, mid-year population by year (ONS estimates for
                     local authorities, Nomis NM_2002_1, added up to CSPs), and SVG map
                     paths of each force area's CSPs.

Northern Ireland has no CSPs (it has Policing and Community Safety Partnerships, which
ONS does not publish lookups for), so it is not covered. Re-run after an ONS release:

    python3 build_csp.py --out docs && cp docs/csps.json web/
"""
import argparse
import csv
import io
import json
import os
import re
import time
import zipfile

from build_ons import ARCGIS, NOMIS, PFA_TO_FORCE, arcgis, dp, get

HERE = os.path.dirname(os.path.abspath(__file__))
LSOA_LAYER = "LSOA21_WD26_LAD26_EW_LU"
CSP_LAYER = "LAD26_CSP26_PFA26_EW_LU"
NOMIS_LSOA = "https://www.nomisweb.co.uk/api/v01/dataset/NM_2014_1.data.csv"
BOUNDS_LAYER = "Community_Safety_Partnerships_December_2023_Boundaries_EW_BGC"
MAP_W = 400          # SVG units across for each force map
MAP_TOL = 0.35       # simplification tolerance, SVG units


def paged(layer, fields):
    """All rows of a lookup layer (the server returns at most 1,000 a request)."""
    total = json.loads(get(f"{ARCGIS}/{layer}/FeatureServer/0/query",
                           {"where": "1=1", "returnCountOnly": "true", "f": "json"}))["count"]
    out = []
    while len(out) < total:
        feats = arcgis(layer, outFields=fields, returnGeometry="false", resultOffset=len(out),
                       resultRecordCount=1000, orderByFields="ObjectId")
        if not feats:
            break
        out += [f["attributes"] for f in feats]
    if len(out) != total:
        raise RuntimeError(f"{layer}: read {len(out)} of {total} rows")
    return out


def build_lookups():
    """CSPs, the CSPs in each local authority, and each LSOA's local authority."""
    csps, lad_csps, lad_by_name = {}, {}, {}
    for f in arcgis(CSP_LAYER, returnGeometry="false"):
        a = f["attributes"]
        force = PFA_TO_FORCE.get(a["PFA26NM"])
        if force is None:
            raise RuntimeError(f"unknown police force area {a['PFA26NM']!r}")
        c = csps.setdefault(a["CSP26CD"], {"id": a["CSP26CD"], "name": a["CSP26NM"], "force": force, "lads": []})
        if c["force"] != force:
            raise RuntimeError(f"{a['CSP26NM']} spans two force areas")
        c["lads"].append(a["LAD26NM"])
        lad_csps.setdefault(a["LAD26CD"], []).append(a["CSP26CD"])
        lad_by_name[a["LAD26NM"]] = a["LAD26CD"]
    lsoa_lad = {r["LSOA21CD"]: r["LAD26CD"] for r in paged(LSOA_LAYER, "LSOA21CD,LAD26CD")}
    missing = set(lsoa_lad.values()) - set(lad_csps)
    if missing:
        raise RuntimeError(f"local authorities with no CSP: {sorted(missing)}")
    for c in csps.values():
        c["lads"] = sorted(set(c["lads"]))
    return dict(sorted(csps.items(), key=lambda kv: kv[1]["name"])), lad_csps, lad_by_name, lsoa_lad


def inside(x, y, rings):
    """Even-odd point-in-polygon over all of a feature's rings."""
    hit = False
    for ring in rings:
        for (x1, y1), (x2, y2) in zip(ring, ring[1:] + ring[:1]):
            if (y1 > y) != (y2 > y) and x < x1 + (y - y1) * (x2 - x1) / (y2 - y1):
                hit = not hit
    return hit


def place_split(lsoa_lad, lad_csps, csps, archive):
    """Place each LSOA in a local authority that holds more than one CSP.

    Some CSPs are still the districts that were merged into a new council (Cumberland,
    Buckinghamshire, ...), and ONS has no LSOA lookup to them. Each LSOA is placed in the
    CSP boundary that holds the average map position of the crimes recorded in it across
    the archive (crime positions are snapped to nearby points but stay near their LSOA).
    """
    split = {lad: codes for lad, codes in lad_csps.items() if len(codes) > 1}
    want = {l for l, lad in lsoa_lad.items() if lad in split}
    cand = sorted({c for codes in split.values() for c in codes})
    where = "CSP23CD IN (" + ",".join(f"'{c}'" for c in cand) + ")"
    geo = {f["attributes"]["CSP23CD"]: f["geometry"]["rings"]
           for f in arcgis(BOUNDS_LAYER, where=where, outSR=4326, returnGeometry="true", outFields="CSP23CD")}
    forces = {csps[c]["force"] for c in cand}
    sums = {}
    name_re = re.compile(r"\d{4}-\d{2}/\d{4}-\d{2}-(.+)-street\.csv$")
    with zipfile.ZipFile(archive) as z:
        for name in z.namelist():
            m = name_re.search(name)
            if not m or m.group(1) not in forces:
                continue
            with z.open(name) as raw:
                for row in csv.DictReader(io.TextIOWrapper(raw, encoding="utf-8-sig", newline="")):
                    code = row["LSOA code"]
                    if code in want and row["Longitude"]:
                        s = sums.setdefault(code, [0.0, 0.0, 0])
                        s[0] += float(row["Longitude"])
                        s[1] += float(row["Latitude"])
                        s[2] += 1
    placed, guessed = {}, []
    for l in sorted(want):
        codes = split[lsoa_lad[l]]
        hit = None
        if l in sums:
            x, y, n = sums[l]
            hit = next((c for c in codes if inside(x / n, y / n, geo[c])), None)
        if hit:
            placed[l] = hit
        else:
            guessed.append(l)
    # LSOAs with no crimes (or a position just outside every boundary): use the CSP that
    # holds most of the LSOAs in the same middle-layer area (same code family as the name).
    for l in guessed:
        codes = split[lsoa_lad[l]]
        votes = {}
        for other, c in placed.items():
            if lsoa_lad[other] == lsoa_lad[l] and other[:-2] == l[:-2]:
                votes[c] = votes.get(c, 0) + 1
        placed[l] = max(votes, key=votes.get) if votes else codes[0]
    return placed, len(guessed), {lad: len([l for l in want if lsoa_lad[l] == lad]) for lad in split}


def nomis_pages(params):
    rows, offset = [], 0
    while True:
        raw = get(NOMIS_LSOA, dict(params, RecordOffset=offset, RecordLimit=25000)).decode("utf-8")
        batch = list(csv.DictReader(io.StringIO(raw)))
        rows += batch
        if len(batch) < 25000:
            return rows
        offset += len(batch)


def build_population(lad_csps, lad_by_name, lsoa_lad, lsoa_csp, csps):
    """Local authority estimates added up to CSPs; councils holding more than one CSP are
    split in proportion to the latest LSOA (small area) estimates."""
    raw = get(NOMIS, {"geography": "TYPE424", "date": "latestMINUS3,latestMINUS2,latestMINUS1,latest",
                      "gender": 0, "c_age": 200, "measures": 20100,
                      "select": "date_name,geography_code,geography_name,obs_value"}).decode("utf-8")
    lsoa_pop = nomis_pages({"geography": "2092957703TYPE151", "date": "latest", "gender": 0, "c_age": 200,
                            "measures": 20100, "select": "geography_code,obs_value"})
    share = {}   # split LAD -> {csp: fraction}
    for r in lsoa_pop:
        l = r["GEOGRAPHY_CODE"]
        lad = lsoa_lad.get(l)
        if lad is None or len(lad_csps[lad]) == 1:
            continue
        d = share.setdefault(lad, {})
        d[lsoa_csp[l]] = d.get(lsoa_csp[l], 0) + int(r["OBS_VALUE"])
    for lad, d in share.items():
        tot = sum(d.values())
        share[lad] = {c: n / tot for c, n in d.items()}
        if len(d) != len(lad_csps[lad]):
            raise RuntimeError(f"{lad}: LSOAs placed in {len(d)} of {len(lad_csps[lad])} CSPs")
    years, unmatched = {}, set()
    for r in csv.DictReader(io.StringIO(raw)):
        code = r["GEOGRAPHY_CODE"]
        if code[0] not in "EW":
            continue
        # Nomis keeps some pre-2024 codes (e.g. Barnsley and Sheffield, recoded after a small
        # boundary change), so fall back to the authority's name.
        lad = code if code in lad_csps else lad_by_name.get(r["GEOGRAPHY_NAME"])
        if lad is None:
            unmatched.add(code)
            continue
        y = years.setdefault(r["DATE_NAME"], {})
        n = int(r["OBS_VALUE"])
        for csp, f in share.get(lad, {lad_csps[lad][0]: 1.0}).items():
            y[csp] = y.get(csp, 0) + n * f
    if unmatched:
        raise RuntimeError(f"local authorities missing from the CSP lookup: {sorted(unmatched)}")
    for y, v in years.items():
        if len(v) != len(csps):
            raise RuntimeError(f"{y}: population for {len(v)} of {len(csps)} CSPs")
    return {y: {k: round(n) for k, n in sorted(years[y].items())} for y in sorted(years)}


def ring_d(pts, tol, min_area):
    area = abs(sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(pts, pts[1:] + pts[:1]))) / 2
    if area < min_area:
        return ""
    far = max(range(len(pts)), key=lambda i: (pts[i][0] - pts[0][0]) ** 2 + (pts[i][1] - pts[0][1]) ** 2)
    simp = dp(pts[:far + 1], tol)[:-1] + dp(pts[far:] + [pts[0]], tol)[:-1]
    if len(simp) < 3:
        return ""
    out, last = [], None
    for x, y in simp:
        p = (round(x, 1), round(y, 1))
        if p != last:
            out.append(p)
            last = p
    return "M" + "L".join(f"{x:g},{y:g}" for x, y in out) + "Z"


def build_maps(csps):
    feats = arcgis(BOUNDS_LAYER, outSR=27700, returnGeometry="true", resultRecordCount=400)
    geo = {f["attributes"]["CSP23CD"]: f["geometry"]["rings"] for f in feats}
    missing = set(csps) - set(geo)
    if missing:
        raise RuntimeError(f"no boundary for {sorted(missing)}")
    by_force = {}
    for code, c in csps.items():
        by_force.setdefault(c["force"], []).append(code)
    maps = {}
    for force, codes in sorted(by_force.items()):
        pts = [p for code in codes for ring in geo[code] for p in ring]
        minE, maxE = min(p[0] for p in pts), max(p[0] for p in pts)
        minN, maxN = min(p[1] for p in pts), max(p[1] for p in pts)
        pad = 0.02 * max(maxE - minE, maxN - minN)
        minE, maxE, minN, maxN = minE - pad, maxE + pad, minN - pad, maxN + pad
        s = MAP_W / (maxE - minE)
        h = round((maxN - minN) * s)
        proj = lambda e, n: ((e - minE) * s, (maxN - n) * s)
        areas = {}
        for code in codes:
            rings = [[proj(e, n) for e, n in ring] for ring in geo[code]]
            biggest = max(abs(sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(r, r[1:] + r[:1]))) / 2
                          for r in rings)
            # keep small islands only relative to the CSP's own size, so tiny CSPs keep their shape
            d = "".join(ring_d(r, MAP_TOL, min(0.8, biggest * 0.02)) for r in rings)
            areas[code] = d
        maps[force] = {"w": MAP_W, "h": h, "areas": areas}
    return maps


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--out", default="docs", help="folder to write csps.json")
    p.add_argument("--archive", required=True, help="data.police.uk bulk archive (zip), used to place LSOAs "
                                                     "in councils that hold more than one CSP")
    a = p.parse_args()
    csps, lad_csps, lad_by_name, lsoa_lad = build_lookups()
    placed, guessed, per_lad = place_split(lsoa_lad, lad_csps, csps, a.archive)
    lsoa = {l: placed.get(l) or lad_csps[lad][0] for l, lad in lsoa_lad.items()}
    codes = list(csps)
    idx = {c: i for i, c in enumerate(codes)}
    with open(os.path.join(HERE, "csp_lookup.json"), "w") as f:
        json.dump({"generated": time.strftime("%Y-%m-%d"),
                   "source": f"ONS {LSOA_LAYER} and {CSP_LAYER}; LSOAs in councils holding more than one CSP "
                             f"placed by crime positions in the police.uk archive",
                   "csps": [{"id": c, "force": csps[c]["force"]} for c in codes],
                   "lsoa": {k: idx[v] for k, v in sorted(lsoa.items())}}, f, separators=(",", ":"))
    print(f"csp_lookup.json: {len(lsoa):,} LSOAs in {len(codes)} CSPs; {sum(per_lad.values())} LSOAs in "
          f"{len(per_lad)} councils with more than one CSP placed by crime positions ({guessed} by neighbours)")
    pop = build_population(lad_csps, lad_by_name, lsoa_lad, lsoa, csps)
    maps = build_maps(csps)
    out = {
        "generated": time.strftime("%Y-%m-%d"),
        "source": "ONS lookups of LSOAs (2021) to local authorities (2026) to Community Safety Partnerships and "
                  "police force areas (2026); ONS mid-year population estimates (Nomis NM_2002_1) for local "
                  "authorities, added up to CSPs; ONS Community Safety Partnerships (December 2023) Boundaries EW "
                  "BGC. Contains OS data © Crown copyright and database right 2023. Source: Office for National "
                  "Statistics licensed under the Open Government Licence v.3.0.",
        "csps": [csps[c] for c in codes],
        "population": pop,
        "maps": maps,
    }
    path = os.path.join(a.out, "csps.json")
    with open(path, "w") as f:
        json.dump(out, f, separators=(",", ":"), ensure_ascii=False)
    ys = list(pop)
    print(f"csps.json: {len(codes)} CSPs in {len(maps)} force areas, population mid-{ys[0]} to mid-{ys[-1]}, "
          f"{os.path.getsize(path) // 1024} KB")


if __name__ == "__main__":
    main()
