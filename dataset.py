"""Shared helpers for the aggregated dataset used by the explorer and reports.

Format (JSON):
  {
    "generated": "YYYY-MM-DD",
    "sources": {"archive": "2026-10", "api_months": ["2026-11", ...]},
    "forces":     [{"id": "norfolk", "name": "Norfolk Constabulary"}, ...],
    "months":     ["2023-11", ...],
    "categories": [{"id": "burglary", "name": "Burglary"}, ...],
    "outcomes":   ["Unable to prosecute suspect", ...],
    "rows":       [[force_idx, month_idx, category_idx, outcome_idx, count], ...]
  }
"""
import json
import time
from collections import defaultdict

ASB = "anti-social-behaviour"
ASB_OUTCOME = "Not applicable (ASB)"
NO_OUTCOME = "No outcome recorded"


def empty():
    return {"generated": time.strftime("%Y-%m-%d"), "sources": {}, "forces": [], "months": [],
            "categories": [], "outcomes": [], "rows": []}


def to_counts(ds):
    """Dataset -> {(force_id, month, category_id, outcome): n} plus lookup metadata."""
    counts = defaultdict(int)
    for f, m, c, o, n in ds["rows"]:
        counts[(ds["forces"][f]["id"], ds["months"][m], ds["categories"][c]["id"], ds["outcomes"][o])] += n
    meta = {"forces": {f["id"]: f["name"] for f in ds["forces"]},
            "categories": {c["id"]: c["name"] for c in ds["categories"]}}
    return counts, meta


def from_counts(counts, force_names, category_names, sources=None):
    forces = sorted({k[0] for k in counts}, key=lambda f: force_names.get(f, f))
    months = sorted({k[1] for k in counts})
    used_cats = {k[2] for k in counts}
    cat_ids = [c for c in category_names if c in used_cats] + sorted(used_cats - set(category_names))
    o_tot = defaultdict(int)
    for k, n in counts.items():
        o_tot[k[3]] += n
    outcomes = sorted(o_tot, key=lambda o: -o_tot[o])
    fi = {f: i for i, f in enumerate(forces)}
    mi = {m: i for i, m in enumerate(months)}
    ci = {c: i for i, c in enumerate(cat_ids)}
    oi = {o: i for i, o in enumerate(outcomes)}
    rows = sorted([fi[f], mi[m], ci[c], oi[o], n] for (f, m, c, o), n in counts.items() if n)
    return {
        "generated": time.strftime("%Y-%m-%d"),
        "sources": sources or {},
        "forces": [{"id": f, "name": force_names.get(f, f)} for f in forces],
        "months": months,
        "categories": [{"id": c, "name": category_names.get(c, c)} for c in cat_ids],
        "outcomes": outcomes,
        "rows": rows,
    }


def load(path):
    with open(path) as f:
        return json.load(f)


def save(ds, path):
    with open(path, "w") as f:
        json.dump(ds, f, separators=(",", ":"))
