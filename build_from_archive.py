#!/usr/bin/env python3
"""Build the all-forces dataset from a data.police.uk bulk archive.

Download the latest archive (all forces, last 36 months) from
https://data.police.uk/data/archive/ , for example
  https://data.police.uk/data/archive/latest.zip
then run:
  python3 build_from_archive.py path/to/archive.zip --out web/data.json

Only the "*-street.csv" files are read. Each crime is counted against the force whose
file it appears in (the force that recorded it), with its "Last outcome category".
"""
import argparse
import csv
import io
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
    a = p.parse_args()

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
                    counts[(fid, (row.get("Month") or month).strip(), cid, outcome)] += 1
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


if __name__ == "__main__":
    main()
