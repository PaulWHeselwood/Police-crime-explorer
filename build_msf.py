#!/usr/bin/env python3
"""Fetch the Home Office Most Similar Forces (MSF) groups for the explorer.

Each police force area in England and Wales has its own group of the 7 force areas most
similar to it on demographic, socio-economic and environmental indicators, with a
similarity score (0 to 1, shown as a percentage; higher is more similar). The City of London is not included
(an outlier on most indicators), and neither is Northern Ireland.

Source: Home Office, "Most Similar Forces" (published 16 July 2026), Annex B,
https://www.gov.uk/government/publications/most-similar-forces

Writes msf.json:  {"groups": {"norfolk": [["suffolk", 0.97], ...], ...}, ...}

    python3 build_msf.py --out docs && cp docs/msf.json web/
"""
import argparse
import io
import json
import os
import time
import urllib.request
import xml.etree.ElementTree as ET
import zipfile

from build_ons import PFA_TO_FORCE

PUBLICATION = "https://www.gov.uk/government/publications/most-similar-forces"
CONTENT_API = "https://www.gov.uk/api/content/government/publications/most-similar-forces"
SHEET = "Annex_B_-_Groups"
NS = {
    "table": "urn:oasis:names:tc:opendocument:xmlns:table:1.0",
    "office": "urn:oasis:names:tc:opendocument:xmlns:office:1.0",
    "text": "urn:oasis:names:tc:opendocument:xmlns:text:1.0",
}


def get(url):
    req = urllib.request.Request(url, headers={"User-Agent": "police-crime-explorer/1.0"})
    with urllib.request.urlopen(req, timeout=120) as r:
        return r.read()


def find_annex():
    """The annex spreadsheet's URL and the publication date, from the GOV.UK content API."""
    d = json.loads(get(CONTENT_API))
    for a in d.get("details", {}).get("attachments", []):
        if "annex" in (a.get("title") or "").lower() and (a.get("url") or "").endswith(".ods"):
            return a["url"], d.get("first_published_at", "")[:10]
    raise RuntimeError("Could not find the annexes spreadsheet on the GOV.UK publication page")


def ods_rows(data, sheet):
    """Rows of one sheet in an .ods file, as lists of cell values (floats or strings)."""
    root = ET.fromstring(zipfile.ZipFile(io.BytesIO(data)).read("content.xml"))
    t = "{%s}" % NS["table"]
    for tbl in root.iter(t + "table"):
        if tbl.get(t + "name") != sheet:
            continue
        rows = []
        for row in tbl.iter(t + "table-row"):
            cells = []
            for c in row:
                if c.tag not in (t + "table-cell", t + "covered-table-cell"):
                    continue
                rep = int(c.get(t + "number-columns-repeated", "1"))
                if c.get("{%s}value-type" % NS["office"]) in ("float", "percentage"):
                    v = float(c.get("{%s}value" % NS["office"]))
                else:
                    v = "".join("".join(p.itertext()) for p in c.iter("{%s}p" % NS["text"])).strip()
                cells += [v] * min(rep, 50)
            rows.append(cells)
        return rows
    raise RuntimeError(f"Sheet {sheet} not found")


def build():
    url, published = find_annex()
    rows = ods_rows(get(url), SHEET)
    groups, current = {}, None
    for r in rows:
        r = (r + ["", "", ""])[:3]
        if r[0] == "Police Force Area":
            continue
        if isinstance(r[0], str) and r[0] in PFA_TO_FORCE:
            current = PFA_TO_FORCE[r[0]]
            groups[current] = []
        if current and isinstance(r[1], str) and r[1] in PFA_TO_FORCE and isinstance(r[2], float):
            groups[current].append([PFA_TO_FORCE[r[1]], round(r[2], 2)])
    bad = {f: len(g) for f, g in groups.items() if len(g) != 7}
    if len(groups) != 42 or bad:
        raise RuntimeError(f"Expected 42 groups of 7; got {len(groups)} groups, uneven: {bad}")
    return {
        "generated": time.strftime("%Y-%m-%d"),
        "published": published,
        "source": "Home Office, Most Similar Forces (Annex B: Most Similar Force groups). Each force area's 7 most "
                  "similar force areas on demographic, socio-economic and environmental indicators, with a "
                  "similarity score (higher is more similar). City of London is not included.",
        "url": PUBLICATION,
        "annex": url,
        "groups": groups,
    }


def main():
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--out", default="docs")
    a = p.parse_args()
    m = build()
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "msf.json"), "w") as f:
        json.dump(m, f, separators=(",", ":"))
    print(f"msf.json: {len(m['groups'])} force groups, published {m['published']}")


if __name__ == "__main__":
    main()
