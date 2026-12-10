#!/usr/bin/env python3
"""Build the all-forces dataset from a data.police.uk bulk archive.

Download the latest archive (all forces, last 36 months) from
https://data.police.uk/data/archive/ , for example
  https://data.police.uk/data/archive/latest.zip
then run:
  python3 build_from_archive.py path/to/archive.zip --out web/data.json

Only the "*-street.csv" files are read. Each crime is counted against the force whose
file it appears in (the force that recorded it), with its "Last outcome category".

With --csp-out it also writes the Community Safety Partnership (CSP) dataset, in the same
format with CSPs in place of forces. A crime goes to the CSP that holds its LSOA (using
csp_lookup.json from build_csp.py) when that CSP is in the recording force's own area.
Crimes with no location, and the few that a force records in another force's area, are
not given a CSP; the counts are kept in "sources.csp_coverage".
"""
import argparse
import csv
import io
import json
import os
import re
import sys
import zipfile
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from police_query import api  # noqa: E402
import dataset  # noqa: E402

NAME_RE = re.compile(r"(\d{4}-\d{2})/\d{4}-\d{2}-(.+)-street\.csv$")


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("archive")
    p.add_argument("--out", required=True)
    p.add_argument("--csp-out", help="also write the CSP dataset here (needs csp_lookup.json)")
    a = p.parse_args()
    csp = None
    if a.csp_out:
        with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "csp_lookup.json")) as f:
            csp = json.load(f)
        csp_force = [c["force"] for c in csp["csps"]]
        csp_ids = [c["id"] for c in csp["csps"]]
        lsoa_csp = csp["lsoa"]
        csp_counts = defaultdict(int)
        coverage = {}   # force -> [crimes, placed, no location, outside the force area]

    api_forces = api("forces", cache=False)
    by_id = {f["id"]: f["name"] for f in api_forces}
    by_name = {f["name"].lower(): f["id"] for f in api_forces}
    dates = api("crimes-street-dates", cache=False)
    cats = {c["url"]: c["name"] for c in api("crime-categories", {"date": dates[0]["date"]})}
    cats.pop("all-crime", None)
    cat_by_name = {v.lower(): k for k, v in cats.items()}

    counts = defaultdict(int)
    force_names = dict(by_id)
    unknown_cats = set()
    with zipfile.ZipFile(a.archive) as z:
        files = [n for n in z.namelist() if NAME_RE.search(n)]
        months = sorted({NAME_RE.search(n).group(1) for n in files})
        sys.stderr.write(f"{len(files)} street files, {months[0]}..{months[-1]}\n")
        for i, name in enumerate(sorted(files), 1):
            month, slug = NAME_RE.search(name).groups()
            with z.open(name) as raw:
                reader = csv.DictReader(io.TextIOWrapper(raw, encoding="utf-8-sig", newline=""))
                fid = None
                for row in reader:
                    if fid is None:
                        rep = (row.get("Reported by") or "").strip()
                        fid = slug if slug in by_id else by_name.get(rep.lower(), slug)
                        if fid not in force_names:
                            force_names[fid] = rep or slug
                    ctype = (row.get("Crime type") or "").strip()
                    cid = cat_by_name.get(ctype.lower())
                    if cid is None:
                        cid = re.sub(r"[^a-z0-9]+", "-", ctype.lower()).strip("-") or "unknown"
                        unknown_cats.add((cid, ctype))
                        cats.setdefault(cid, ctype)
                    if cid == dataset.ASB:
                        outcome = dataset.ASB_OUTCOME
                    else:
                        outcome = (row.get("Last outcome category") or "").strip() or dataset.NO_OUTCOME
                    mon = (row.get("Month") or month).strip()
                    counts[(fid, mon, cid, outcome)] += 1
                    if csp is not None:
                        ci = lsoa_csp.get((row.get("LSOA code") or "").strip())
                        ok = ci is not None and csp_force[ci] == fid
                        if ok:
                            csp_counts[(csp_ids[ci], mon, cid, outcome)] += 1
                        if cid != dataset.ASB:   # coverage counts crimes only
                            cov = coverage.setdefault(fid, [0, 0, 0, 0])
                            cov[0] += 1
                            cov[1 if ok else 2 if ci is None else 3] += 1
            sys.stderr.write(f"\r{i}/{len(files)} {name}".ljust(80))
    sys.stderr.write("\n")
    if unknown_cats:
        sys.stderr.write(f"Unmapped crime types kept as-is: {sorted(unknown_cats)}\n")

    ds = dataset.from_counts(counts, force_names, cats,
                             sources={"archive": months[-1], "archive_months": [months[0], months[-1]],
                                      "api_months": []})
    dataset.save(ds, a.out)
    total = sum(r[4] for r in ds["rows"])
    print(f"Wrote {a.out}: {len(ds['forces'])} forces, {len(ds['months'])} months, "
          f"{len(ds['rows']):,} rows, {total:,} records")
    if csp is not None:
        with open(os.path.join(os.path.dirname(a.csp_out) or ".", "csps.json")) as f:
            names = {c["id"]: c["name"] for c in json.load(f)["csps"]}
        cds = dataset.from_counts(csp_counts, names, cats,
                                  sources={"archive": months[-1], "archive_months": [months[0], months[-1]],
                                           "csp_coverage": {k: dict(zip(["crimes", "placed", "no_location",
                                                                         "other_force_area"], v))
                                                            for k, v in sorted(coverage.items())}})
        dataset.save(cds, a.csp_out)
        placed = sum(v[1] for v in coverage.values())
        print(f"Wrote {a.csp_out}: {len(cds['forces'])} CSPs, {len(cds['rows']):,} rows, {placed:,} crimes "
              f"placed of {sum(v[0] for v in coverage.values()):,} (anti-social behaviour not counted)")


if __name__ == "__main__":
    main()
