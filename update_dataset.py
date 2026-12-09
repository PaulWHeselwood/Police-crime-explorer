#!/usr/bin/env python3
"""Add newly published months to the dataset using the data.police.uk API.

  python3 update_dataset.py --data web/data.json            # add any new months, all forces
  python3 update_dataset.py --data web/data.json --keep 36  # and drop months beyond a 36-month window

Each new month needs one request per neighbourhood (about 4,900 across all forces), so
a monthly update takes roughly 15-30 minutes. Outcomes for months already in the dataset
are not refreshed; rebuild from a newer bulk archive (build_from_archive.py) now and then
to pick up outcome changes.
"""
import argparse
import os
import sys
from collections import defaultdict

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from police_query import api, fetch_force_crimes, outcome_of  # noqa: E402
import dataset  # noqa: E402


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--data", required=True)
    p.add_argument("--keep", type=int, default=0, help="keep only the latest N months (0 = keep all)")
    p.add_argument("--workers", type=int, default=10)
    p.add_argument("--force", action="append", help="limit to these force ids (default all)")
    a = p.parse_args()

    ds = dataset.load(a.data)
    counts, meta = dataset.to_counts(ds)
    have = set(ds["months"])
    published = sorted(d["date"] for d in api("crimes-street-dates", cache=False))
    new = [m for m in published if m > max(have)] if have else published[-1:]
    if not new:
        print(f"Up to date: latest month {max(have)}")
    else:
        forces = api("forces", cache=False)
        if a.force:
            forces = [f for f in forces if f["id"] in a.force]
        cats = {c["url"]: c["name"] for c in api("crime-categories", {"date": new[-1]})}
        cats.pop("all-crime", None)
        meta["categories"].update(cats)
        for i, f in enumerate(forces, 1):
            sys.stderr.write(f"[{i}/{len(forces)}] {f['name']} {new[0]}..{new[-1]}\n")
            meta["forces"].setdefault(f["id"], f["name"])
            for c in fetch_force_crimes(f["id"], new, a.workers):
                o = dataset.ASB_OUTCOME if c["category"] == dataset.ASB else outcome_of(c)
                counts[(f["id"], c["month"], c["category"], o)] += 1
        ds.setdefault("sources", {}).setdefault("api_months", [])
        ds["sources"]["api_months"] = sorted(set(ds["sources"]["api_months"]) | set(new))
        print(f"Added {', '.join(new)}")

    if a.keep:
        months = sorted({k[1] for k in counts})[-a.keep:]
        counts = defaultdict(int, {k: n for k, n in counts.items() if k[1] in months})
    out = dataset.from_counts(counts, meta["forces"], meta["categories"], ds.get("sources"))
    dataset.save(out, a.data)
    print(f"Saved {a.data}: {len(out['forces'])} forces, {out['months'][0]}..{out['months'][-1]}")


if __name__ == "__main__":
    main()
