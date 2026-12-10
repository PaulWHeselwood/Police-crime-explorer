#!/usr/bin/env python3
"""Fetch ONS population estimates and police force area boundaries for the explorer.

Writes two files next to the crime data:

  population.json   Mid-year population estimates for each police force area, by year,
                    keyed by the police.uk force id. Built by adding up the ONS local
                    authority estimates (Nomis dataset NM_2002_1) using the ONS lookup of
                    local authorities to police force areas. Northern Ireland is the sum
                    of its 11 council areas, which Nomis also carries.
  forces_map.json   SVG path data for each force area, projected on the British National
                    Grid, simplified for the screen, with a magnified London inset.
                    Boundaries: ONS Police Force Areas (Dec 2024) EW BUC, and the Northern
                    Ireland outline from ONS Countries (Dec 2024) UK BUC.

Population estimates come out once a year (usually summer); boundaries change rarely.
Re-run this after an ONS release:

    python3 build_ons.py --out docs
    cp docs/population.json docs/forces_map.json web/
"""
import argparse
import csv
import io
import json
import math
import os
import time
import urllib.parse
import urllib.request

NOMIS = "https://www.nomisweb.co.uk/api/v01/dataset/NM_2002_1.data.csv"
ARCGIS = "https://services1.arcgis.com/ESMARspQHYMw9BZ9/arcgis/rest/services"
PFA_LAYER = "Police_Force_Areas_Dec_2024_EW_BUC"
CTRY_LAYER = "Countries_December_2024_Boundaries_UK_BUC"
LOOKUP_LAYER = "LAD23_CSP23_PFA23_EW_LU"   # matches Nomis TYPE424 (local authorities as of April 2023)

# ONS police force area name -> police.uk force id
PFA_TO_FORCE = {
    "Avon and Somerset": "avon-and-somerset", "Bedfordshire": "bedfordshire", "Cambridgeshire": "cambridgeshire",
    "Cheshire": "cheshire", "London, City of": "city-of-london", "Cleveland": "cleveland", "Cumbria": "cumbria",
    "Derbyshire": "derbyshire", "Devon & Cornwall": "devon-and-cornwall", "Dorset": "dorset", "Durham": "durham",
    "Dyfed-Powys": "dyfed-powys", "Essex": "essex", "Gloucestershire": "gloucestershire",
    "Greater Manchester": "greater-manchester", "Gwent": "gwent", "Hampshire": "hampshire",
    "Hertfordshire": "hertfordshire", "Humberside": "humberside", "Kent": "kent", "Lancashire": "lancashire",
    "Leicestershire": "leicestershire", "Lincolnshire": "lincolnshire", "Merseyside": "merseyside",
    "Metropolitan Police": "metropolitan", "Norfolk": "norfolk", "North Wales": "north-wales",
    "North Yorkshire": "north-yorkshire", "Northamptonshire": "northamptonshire", "Northumbria": "northumbria",
    "Nottinghamshire": "nottinghamshire", "South Wales": "south-wales", "South Yorkshire": "south-yorkshire",
    "Staffordshire": "staffordshire", "Suffolk": "suffolk", "Surrey": "surrey", "Sussex": "sussex",
    "Thames Valley": "thames-valley", "Warwickshire": "warwickshire", "West Mercia": "west-mercia",
    "West Midlands": "west-midlands", "West Yorkshire": "west-yorkshire", "Wiltshire": "wiltshire",
}
NI_FORCE = "northern-ireland"

# Map frame in British National Grid metres (England, Wales and Northern Ireland; Scotland is not covered).
FRAME = (0, -10_000, 670_000, 670_000)   # minE, minN, maxE, maxN
WIDTH = 600                               # SVG units across
LONDON_BOX = (500_000, 152_000, 565_000, 204_000)   # area shown in the inset
INSET_AT = (430, 10, 2.6)                 # inset top-left (SVG units) and magnification vs the main map
TOLERANCE = 0.25                          # simplification tolerance, SVG units


def get(url, params=None, tries=4):
    if params:
        url += "?" + urllib.parse.urlencode(params)
    for i in range(tries):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "police-crime-explorer/1.0"})
            with urllib.request.urlopen(req, timeout=120) as r:
                return r.read()
        except Exception:
            if i == tries - 1:
                raise
            time.sleep(2 * (i + 1))


def arcgis(layer, **params):
    q = {"where": "1=1", "outFields": "*", "f": "json", "resultRecordCount": 2000}
    q.update(params)
    d = json.loads(get(f"{ARCGIS}/{layer}/FeatureServer/0/query", q))
    if "error" in d:
        raise RuntimeError(f"{layer}: {d['error']}")
    return d["features"]


# ---------------------------------------------------------------- population
def build_population():
    lookup = {f["attributes"]["LAD23CD"]: f["attributes"]["PFA23NM"]
              for f in arcgis(LOOKUP_LAYER, returnGeometry="false")}
    raw = get(NOMIS, {"geography": "TYPE424", "date": "latestMINUS3,latestMINUS2,latestMINUS1,latest",
                      "gender": 0, "c_age": 200, "measures": 20100,
                      "select": "date_name,geography_code,obs_value"}).decode("utf-8")
    years, unmatched = {}, set()
    for r in csv.DictReader(io.StringIO(raw)):
        code, year, n = r["GEOGRAPHY_CODE"], r["DATE_NAME"], int(r["OBS_VALUE"])
        if code.startswith("N"):
            force = NI_FORCE
        elif code[0] in "EW":
            pfa = lookup.get(code)
            if pfa is None:
                unmatched.add(code)
                continue
            force = PFA_TO_FORCE[pfa]
        else:
            continue   # Scotland: not covered by police.uk
        years.setdefault(year, {}).setdefault(force, 0)
        years[year][force] += n
    if unmatched:
        raise RuntimeError(f"local authorities missing from the force area lookup: {sorted(unmatched)}")
    for y, forces in years.items():
        if len(forces) != len(PFA_TO_FORCE) + 1:
            raise RuntimeError(f"{y}: expected {len(PFA_TO_FORCE) + 1} force areas, got {len(forces)}")
    return {
        "generated": time.strftime("%Y-%m-%d"),
        "source": "ONS mid-year population estimates (Nomis NM_2002_1) for local authorities, summed to police "
                  "force areas with the ONS local authority to police force area lookup. Northern Ireland: "
                  "sum of its council areas.",
        "years": {y: dict(sorted(years[y].items())) for y in sorted(years)},
    }


# ---------------------------------------------------------------- map
def project(e, n):
    minE, minN, maxE, maxN = FRAME
    s = WIDTH / (maxE - minE)
    return (e - minE) * s, (maxN - n) * s


def dp(points, tol):
    """Douglas-Peucker simplification of an open polyline."""
    if len(points) < 3:
        return points
    keep = [False] * len(points)
    keep[0] = keep[-1] = True
    stack = [(0, len(points) - 1)]
    while stack:
        a, b = stack.pop()
        (x1, y1), (x2, y2) = points[a], points[b]
        dx, dy = x2 - x1, y2 - y1
        L = math.hypot(dx, dy) or 1e-12
        best, idx = -1, -1
        for i in range(a + 1, b):
            x0, y0 = points[i]
            d = abs(dy * x0 - dx * y0 + x2 * y1 - y2 * x1) / L
            if d > best:
                best, idx = d, i
        if best > tol:
            keep[idx] = True
            stack += [(a, idx), (idx, b)]
    return [p for p, k in zip(points, keep) if k]


def ring_path(ring, transform, tol, min_area):
    pts = [transform(*project(e, n)) for e, n in ring]
    # area filter drops specks (tiny islands) that would only add bytes
    area = abs(sum(x1 * y2 - x2 * y1 for (x1, y1), (x2, y2) in zip(pts, pts[1:] + pts[:1]))) / 2
    if area < min_area:
        return ""
    # split the closed ring at its farthest point so DP keeps the shape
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


def feature_path(rings, transform=lambda x, y: (x, y), tol=TOLERANCE, min_area=0.6):
    return "".join(ring_path(r, transform, tol, min_area) for r in rings)


def build_map():
    feats = arcgis(PFA_LAYER, outSR=27700, returnGeometry="true")
    ctry = arcgis(CTRY_LAYER, outSR=27700, returnGeometry="true")
    ni = next(f for f in ctry if f["attributes"]["CTRY24NM"] == "Northern Ireland")
    minE, minN, maxE, maxN = FRAME
    height = round(WIDTH * (maxN - minN) / (maxE - minE))
    forces = {}
    for f in feats:
        fid = PFA_TO_FORCE[f["attributes"]["PFA24NM"]]
        forces[fid] = {"d": feature_path(f["geometry"]["rings"])}
    forces[NI_FORCE] = {"d": feature_path(ni["geometry"]["rings"])}
    # London inset: Metropolitan and City of London, magnified.
    ix, iy, mag = INSET_AT
    lx0, ly1 = project(LONDON_BOX[0], LONDON_BOX[1])
    lx1, ly0 = project(LONDON_BOX[2], LONDON_BOX[3])
    tf = lambda x, y: (ix + (x - lx0) * mag, iy + (y - ly0) * mag)
    inset = {"x": ix, "y": iy, "w": round((lx1 - lx0) * mag, 1), "h": round((ly1 - ly0) * mag, 1),
             "src": [round(lx0, 1), round(ly0, 1), round(lx1 - lx0, 1), round(ly1 - ly0, 1)], "forces": {}}
    for f in feats:
        fid = PFA_TO_FORCE[f["attributes"]["PFA24NM"]]
        if fid in ("metropolitan", "city-of-london"):
            inset["forces"][fid] = feature_path(f["geometry"]["rings"], tf, tol=TOLERANCE / mag * 2, min_area=0.1)
    return {
        "generated": time.strftime("%Y-%m-%d"),
        "source": "ONS Police Force Areas (December 2024) Boundaries EW BUC; Northern Ireland from ONS Countries "
                  "(December 2024) Boundaries UK BUC. Contains OS data © Crown copyright and database right 2024. "
                  "Source: Office for National Statistics licensed under the Open Government Licence v.3.0.",
        "width": WIDTH, "height": height,
        "names": {fid: name for name, fid in PFA_TO_FORCE.items()} | {NI_FORCE: "Northern Ireland"},
        "forces": forces,
        "inset": inset,
    }


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--out", default="docs", help="folder to write population.json and forces_map.json")
    p.add_argument("--only", choices=["population", "map"])
    a = p.parse_args()
    os.makedirs(a.out, exist_ok=True)
    if a.only != "map":
        pop = build_population()
        with open(os.path.join(a.out, "population.json"), "w") as f:
            json.dump(pop, f, separators=(",", ":"))
        ys = list(pop["years"])
        print(f"population.json: {len(pop['years'][ys[-1]])} force areas, mid-{ys[0]} to mid-{ys[-1]}")
    if a.only != "population":
        m = build_map()
        path = os.path.join(a.out, "forces_map.json")
        with open(path, "w") as f:
            json.dump(m, f, separators=(",", ":"))
        print(f"forces_map.json: {len(m['forces'])} areas, {os.path.getsize(path) // 1024} KB")


if __name__ == "__main__":
    main()
