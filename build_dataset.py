#!/usr/bin/env python3
"""Build an aggregated dataset (force x month x crime type x outcome counts) for the filter UI.

  python3 build_dataset.py --force norfolk --force suffolk --from 2023-10 --to 2026-09 --out web/data.json
"""
import argparse, json, sys
from police_query import api, resolve_force, months_between, fetch_force_crimes, aggregate

p = argparse.ArgumentParser()
p.add_argument("--force", action="append", required=True)
p.add_argument("--from", dest="start", required=True)
p.add_argument("--to", dest="end", required=True)
p.add_argument("--out", required=True)
a = p.parse_args()

months = months_between(a.start, a.end)
crimes = {}
forces = []
for f in a.force:
    force = resolve_force(f)
    forces.append(force)
    sys.stderr.write(f"== {force['name']}\n")
    crimes[force["id"]] = fetch_force_crimes(force["id"], months)
out = aggregate(crimes, forces, months)
with open(a.out, "w") as fh:
    json.dump(out, fh, separators=(",", ":"))
print(f"Wrote {a.out}: {len(out['rows'])} rows")
