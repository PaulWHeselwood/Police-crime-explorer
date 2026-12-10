#!/usr/bin/env python3
"""
police_query.py - quick query tool for the data.police.uk API.

Builds force-level crime and outcome summaries by:
  1. fetching every neighbourhood boundary for the chosen force,
  2. pulling street-level crimes for each boundary and month (POST /crimes-street),
  3. adding crimes the force recorded with no location (/crimes-no-location),
  4. de-duplicating on crime id (neighbourhood boundaries overlap at the edges).

Each crime carries its latest outcome ("outcome_status"), which is used for the
outcome breakdowns. Responses are cached on disk, so repeat queries are fast.

Usage examples
  python3 police_query.py serve            # explorer for all forces in your browser
  python3 police_query.py report --force norfolk --from 2026-01 --to 2026-03 --out norfolk.html
  python3 police_query.py forces
  python3 police_query.py categories
  python3 police_query.py query --force norfolk --from 2026-01 --to 2026-03
  python3 police_query.py query --force norfolk --from 2026-01 --to 2026-03 \
        --category burglary --category shoplifting --html report.html --csv crimes.csv
  python3 police_query.py query --force norfolk --from 2026-01 --to 2026-03 --view outcomes

Only the Python standard library is needed (Python 3.8+).
"""
import argparse
import concurrent.futures as cf
import csv
import hashlib
import html
import json
import os
import sys
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import Counter, defaultdict

API = "https://data.police.uk/api"
CACHE_DIR = os.environ.get("POLICE_QUERY_CACHE",
                           os.path.join(os.path.dirname(os.path.abspath(__file__)), ".cache"))
ASB = "anti-social-behaviour"
NO_OUTCOME = "No outcome recorded"

# ---------------------------------------------------------------- HTTP layer

class RateLimiter:
    """API allows 15 requests/second (burst 30); stay comfortably under."""
    def __init__(self, per_sec=10):
        self.gap = 1.0 / per_sec
        self.lock = threading.Lock()
        self.next_t = 0.0

    def wait(self):
        with self.lock:
            now = time.monotonic()
            t = max(now, self.next_t)
            self.next_t = t + self.gap
        if t > now:
            time.sleep(t - now)

_limiter = RateLimiter()


def _cache_path(key):
    return os.path.join(CACHE_DIR, hashlib.sha1(key.encode()).hexdigest() + ".json")


def api(path, params=None, post=None, cache=True):
    """GET (or POST form data) a JSON endpoint, with disk cache + retries."""
    url = f"{API}/{path}"
    if params:
        url += "?" + urllib.parse.urlencode(params)
    body = urllib.parse.urlencode(post).encode() if post else None
    key = url + "|" + (body.decode() if body else "")
    cp = _cache_path(key)
    if cache and os.path.exists(cp):
        with open(cp) as f:
            return json.load(f)
    for attempt in range(6):
        _limiter.wait()
        try:
            req = urllib.request.Request(url, data=body,
                                         headers={"User-Agent": "police-query-tool/1.0"})
            with urllib.request.urlopen(req, timeout=120) as r:
                raw = r.read()
            data = json.loads(raw) if raw.strip() else []
            break
        except urllib.error.HTTPError as e:
            if e.code == 404:
                data = []
                break
            if e.code == 503:
                # The API returns 503 when an area has > 10,000 crimes.
                raise RuntimeError(f"Area too large (over 10,000 crimes): {path}") from e
            if e.code == 429 or e.code >= 500:
                time.sleep(1.5 * (attempt + 1))
                continue
            raise
        except (urllib.error.URLError, TimeoutError, ConnectionError):
            time.sleep(2 * (attempt + 1))
    else:
        raise RuntimeError(f"Failed after retries: {url}")
    if cache:
        os.makedirs(CACHE_DIR, exist_ok=True)
        with open(cp, "w") as f:
            json.dump(data, f)
    return data

# ---------------------------------------------------------------- helpers

def months_between(start, end):
    y, m = map(int, start.split("-"))
    ey, em = map(int, end.split("-"))
    out = []
    while (y, m) <= (ey, em):
        out.append(f"{y:04d}-{m:02d}")
        m += 1
        if m == 13:
            y, m = y + 1, 1
    return out


def resolve_force(name):
    forces = api("forces")
    q = name.lower().strip()
    for f in forces:
        if q in (f["id"], f["name"].lower()):
            return f
    matches = [f for f in forces if q in f["id"] or q in f["name"].lower()]
    if len(matches) == 1:
        return matches[0]
    opts = ", ".join(f["id"] for f in (matches or forces))
    sys.exit(f"Unknown or ambiguous force '{name}'. Options: {opts}")


def category_names(month):
    return {c["url"]: c["name"] for c in api("crime-categories", {"date": month})}


def progress(msg):
    sys.stderr.write("\r" + msg.ljust(70))
    sys.stderr.flush()

# ---------------------------------------------------------------- data collection

def fetch_force_crimes(force_id, months, workers=8):
    neighbourhoods = api(f"{force_id}/neighbourhoods")
    polys = {}

    def get_boundary(n):
        pts = api(f"{force_id}/{n['id']}/boundary")
        return n["id"], ":".join(f"{p['latitude']},{p['longitude']}" for p in pts)

    with cf.ThreadPoolExecutor(workers) as ex:
        for i, (nid, poly) in enumerate(ex.map(get_boundary, neighbourhoods), 1):
            polys[nid] = poly
            progress(f"Boundaries {i}/{len(neighbourhoods)}")
    sys.stderr.write("\n")

    jobs = [(nid, poly, m) for nid, poly in polys.items() if poly for m in months]
    crimes = {}
    lock = threading.Lock()

    def get_street(job):
        nid, poly, month = job
        return api("crimes-street/all-crime", post={"poly": poly, "date": month})

    done = 0
    with cf.ThreadPoolExecutor(workers) as ex:
        for rows in ex.map(get_street, jobs):
            with lock:
                for c in rows:
                    crimes[c["id"]] = c
            done += 1
            progress(f"Street-level crimes {done}/{len(jobs)}")
    sys.stderr.write("\n")

    for m in months:
        for c in api("crimes-no-location", {"category": "all-crime", "force": force_id, "date": m}):
            crimes[c["id"]] = c
    return list(crimes.values())


def outcome_of(c):
    o = c.get("outcome_status")
    return o["category"] if o and o.get("category") else NO_OUTCOME

# ---------------------------------------------------------------- aggregation (used by the filter UI)

def aggregate(crimes_by_force, forces, months):
    """Compact counts: rows of [force, month, category, outcome, n] as indexes into lookup lists."""
    cats = {c["url"]: c["name"] for c in api("crime-categories", {"date": months[-1]})}
    cats.pop("all-crime", None)
    cat_ids, outcomes = list(cats), []
    o_idx, counts = {}, {}
    for fi, f in enumerate(forces):
        for c in crimes_by_force[f["id"]]:
            if c["month"] not in months:
                continue
            if c["category"] not in cats:
                cats[c["category"]] = c["category"]
                cat_ids.append(c["category"])
            o = "Not applicable (ASB)" if c["category"] == ASB else outcome_of(c)
            if o not in o_idx:
                o_idx[o] = len(outcomes)
                outcomes.append(o)
            k = (fi, months.index(c["month"]), cat_ids.index(c["category"]), o_idx[o])
            counts[k] = counts.get(k, 0) + 1
    return {
        "generated": time.strftime("%Y-%m-%d"),
        "forces": [{"id": f["id"], "name": f["name"]} for f in forces],
        "months": months,
        "categories": [{"id": c, "name": cats[c]} for c in cat_ids],
        "outcomes": outcomes,
        "rows": [list(k) + [n] for k, n in sorted(counts.items())],
    }

# ---------------------------------------------------------------- analysis

def summarise(crimes, months, categories=None, include_asb=False):
    if categories:
        crimes = [c for c in crimes if c["category"] in categories]
    asb = [c for c in crimes if c["category"] == ASB]
    recorded = crimes if include_asb else [c for c in crimes if c["category"] != ASB]

    by_cat = Counter(c["category"] for c in recorded)
    by_cat_month = defaultdict(Counter)
    for c in recorded:
        by_cat_month[c["category"]][c["month"]] += 1
    month_tot = Counter(c["month"] for c in recorded)

    outcomes = defaultdict(Counter)
    for c in recorded:
        if c["category"] == ASB:
            continue  # ASB incidents have no outcomes
        outcomes[c["category"]][outcome_of(c)] += 1
    overall = Counter()
    for oc in outcomes.values():
        overall.update(oc)

    return {
        "months": months,
        "total": len(recorded),
        "asb_count": len(asb),
        "include_asb": include_asb,
        "by_cat": by_cat,
        "by_cat_month": by_cat_month,
        "month_tot": month_tot,
        "outcomes": outcomes,
        "overall": overall,
        "crimes": recorded,
    }


def pct(n, d):
    return 100.0 * n / d if d else 0.0

# ---------------------------------------------------------------- console output

def print_table(headers, rows, aligns=None):
    widths = [max(len(str(h)), *(len(str(r[i])) for r in rows)) if rows else len(str(h))
              for i, h in enumerate(headers)]
    aligns = aligns or ["<"] + [">"] * (len(headers) - 1)
    fmt = "  ".join(f"{{:{a}{w}}}" for a, w in zip(aligns, widths))
    print(fmt.format(*headers))
    print("  ".join("-" * w for w in widths))
    for r in rows:
        print(fmt.format(*r))
    print()


def print_report(s, force, names, view):
    months = s["months"]
    title = f"{force['name']}  |  {months[0]} to {months[-1]}"
    print("\n" + "=" * len(title) + f"\n{title}\n" + "=" * len(title))
    basis = "incl. anti-social behaviour" if s["include_asb"] else "excl. anti-social behaviour"
    print(f"Recorded crime ({basis}): {s['total']:,}   |   ASB incidents: {s['asb_count']:,}\n")

    if view in ("all", "crimes"):
        print("CRIME BY TYPE - volume and % of recorded crime")
        hdr = ["Crime type"] + months + ["Total", "% of total"]
        rows = []
        for cat, n in s["by_cat"].most_common():
            rows.append([names.get(cat, cat)] + [f"{s['by_cat_month'][cat][m]:,}" for m in months]
                        + [f"{n:,}", f"{pct(n, s['total']):.1f}%"])
        rows.append(["TOTAL"] + [f"{s['month_tot'][m]:,}" for m in months]
                    + [f"{s['total']:,}", "100.0%"])
        print_table(hdr, rows)

    if view in ("all", "overview"):
        print("OUTCOME OVERVIEW - all crime types combined")
        tot = sum(s["overall"].values())
        rows = [[o, f"{n:,}", f"{pct(n, tot):.1f}%"] for o, n in s["overall"].most_common()]
        print_table(["Outcome", "Crimes", "%"], rows)

    if view in ("all", "outcomes"):
        print("OUTCOMES BY CRIME TYPE")
        for cat, _ in s["by_cat"].most_common():
            oc = s["outcomes"].get(cat)
            if not oc:
                continue
            tot = sum(oc.values())
            print(f"-- {names.get(cat, cat)} ({tot:,})")
            print_table(["Outcome", "Crimes", "%"],
                        [[o, f"{n:,}", f"{pct(n, tot):.1f}%"] for o, n in oc.most_common()])

# ---------------------------------------------------------------- CSV / HTML output

def write_csv(path, crimes, names):
    with open(path, "w", newline="") as f:
        w = csv.writer(f)
        w.writerow(["id", "month", "category", "category_name", "outcome", "outcome_date",
                    "street", "latitude", "longitude"])
        for c in sorted(crimes, key=lambda c: (c["month"], c["category"])):
            loc = c.get("location") or {}
            o = c.get("outcome_status") or {}
            w.writerow([c["id"], c["month"], c["category"], names.get(c["category"], c["category"]),
                        outcome_of(c), o.get("date", ""),
                        (loc.get("street") or {}).get("name", ""),
                        loc.get("latitude", ""), loc.get("longitude", "")])


def write_html(path, s, force, names):
    from html_report import render  # local module
    with open(path, "w") as f:
        f.write(render(s, force, names))

# ---------------------------------------------------------------- explorer & reports

HERE = os.path.dirname(os.path.abspath(__file__))
PAGE_SHELL = ('<!doctype html><html lang="en"><head><meta charset="utf-8">'
              '<meta name="viewport" content="width=device-width,initial-scale=1,viewport-fit=cover">'
              '</head><body>{}</body></html>')


def explorer_page():
    with open(os.path.join(HERE, "web", "explorer.html")) as f:
        return f.read()


def serve(port, data_path, open_browser=True):
    """Serve the explorer and its dataset on localhost."""
    import http.server
    import webbrowser

    class Handler(http.server.BaseHTTPRequestHandler):
        def _send(self, code, body, ctype):
            data = body if isinstance(body, bytes) else body.encode()
            self.send_response(code)
            self.send_header("Content-Type", ctype + "; charset=utf-8")
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def log_message(self, fmt, *args):
            pass

        def do_GET(self):
            path = urllib.parse.urlparse(self.path).path
            if path in ("/", "/index.html"):
                return self._send(200, PAGE_SHELL.format(explorer_page()), "text/html")
            if path == "/data.json":
                with open(data_path, "rb") as f:
                    return self._send(200, f.read(), "application/json")
            if path in ("/population.json", "/forces_map.json", "/msf.json", "/csps.json", "/csp_data.json"):
                # optional: build_ons.py, build_msf.py, build_csp.py + build_from_archive.py --csp-out
                aux = os.path.join(os.path.dirname(os.path.abspath(data_path)), path[1:])
                if os.path.exists(aux):
                    with open(aux, "rb") as f:
                        return self._send(200, f.read(), "application/json")
            return self._send(404, "not found", "text/plain")

    srv = http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)
    url = f"http://127.0.0.1:{port}/"
    print(f"Police Crime Explorer running at {url}  (Ctrl+C to stop)")
    if open_browser:
        threading.Timer(0.8, lambda: webbrowser.open(url)).start()
    try:
        srv.serve_forever()
    except KeyboardInterrupt:
        pass


def build_report(data_path, out, force=None, start=None, end=None, view=None, csp=None):
    """Write a self-contained HTML report (the explorer with its data embedded and preset)."""
    import dataset as dsmod
    ds = dsmod.load(data_path)
    months = ds["months"]
    end = end or months[-1]
    start = start or months[max(0, len(months) - 12)]
    if force:
        ids = {f["id"] for f in ds["forces"]}
        if force not in ids:
            match = [f["id"] for f in ds["forces"] if force.lower() in (f["id"], f["name"].lower())
                     or force.lower() in f["name"].lower()]
            if len(match) != 1:
                sys.exit(f"Unknown force '{force}'. Options: {', '.join(sorted(ids))}")
            force = match[0]
    here = os.path.dirname(os.path.abspath(data_path))
    csp_meta = csp_ds = None
    if csp:
        try:
            with open(os.path.join(here, "csps.json")) as f:
                csp_meta = json.load(f)
            csp_ds = dsmod.load(os.path.join(here, "csp_data.json"))
        except FileNotFoundError:
            sys.exit("CSP reports need csps.json and csp_data.json beside the data (build_csp.py, build_from_archive.py --csp-out).")
        match = [c for c in csp_meta["csps"] if csp.lower() in (c["id"].lower(), c["name"].lower())] or \
                [c for c in csp_meta["csps"] if csp.lower() in c["name"].lower()]
        if len(match) != 1:
            sys.exit(f"Unknown or ambiguous Community Safety Partnership '{csp}'" +
                     (f": {', '.join(c['name'] for c in match[:12])}" if match else ""))
        unit = match[0]
        csp, force = unit["id"], unit["force"]
        # Only the partnerships in this force travel with the report (the comparisons need them).
        keep_ids = {c["id"] for c in csp_meta["csps"] if c["force"] == unit["force"]}
        csp_meta = dict(csp_meta, csps=[c for c in csp_meta["csps"] if c["id"] in keep_ids],
                        population={y: {k: v for k, v in p.items() if k in keep_ids} for y, p in csp_meta["population"].items()},
                        maps={unit["force"]: csp_meta["maps"][unit["force"]]})
    # Keep the chosen months plus the same months a year earlier (for change figures).
    sel = [m for m in months if start <= m <= end]
    if not sel:
        sys.exit(f"No data between {start} and {end}. Data covers {months[0]}..{months[-1]}.")
    keep = set(sel) | {f"{int(m[:4]) - 1}{m[4:]}" for m in sel}
    idx = {i for i, m in enumerate(months) if m in keep}
    new_months = [m for m in months if m in keep]
    remap = {old: new for new, old in enumerate(sorted(idx))}
    ds = dict(ds, months=new_months,
              rows=[[f, remap[m], c, o, n] for f, m, c, o, n in ds["rows"] if m in idx])
    if csp_ds is not None:
        cidx = {i for i, c in enumerate(csp_ds["forces"]) if c["id"] in keep_ids}
        cmon = {i for i, m in enumerate(csp_ds["months"]) if m in keep}
        fre = {old: new for new, old in enumerate(sorted(cidx))}
        mre = {old: new for new, old in enumerate(sorted(cmon))}
        csp_ds = dict(csp_ds, forces=[csp_ds["forces"][i] for i in sorted(cidx)],
                      months=[csp_ds["months"][i] for i in sorted(cmon)],
                      rows=[[fre[f], mre[m], c, o, n] for f, m, c, o, n in csp_ds["rows"] if f in cidx and m in cmon])
    preset = {"view": view or ("csp" if csp else "force" if force else "national"), "force": force, "from": start, "to": end}
    if csp:
        preset["csp"] = csp
    page = explorer_page()
    title = (f"{unit['name']} Community Safety Partnership" if csp else
             next(f["name"] for f in ds["forces"] if f["id"] == force) if force else "All Forces") + " Crime Report"
    page = page.replace("<title>Police Crime Explorer</title>", f"<title>{html.escape(title)}</title>", 1)
    blob = lambda o: json.dumps(o, separators=(",", ":")).replace("<", "\\u003c")
    embed = '<script type="application/json" id="embedded-data">' + blob(ds) + "</script>"
    # Population, map and most similar forces (build_ons.py, build_msf.py) travel with the report when they sit beside the data.
    for name, el in (("population.json", "embedded-pop"), ("forces_map.json", "embedded-map"), ("msf.json", "embedded-msf")):
        aux = os.path.join(os.path.dirname(os.path.abspath(data_path)), name)
        if os.path.exists(aux):
            with open(aux) as f:
                embed += f'<script type="application/json" id="{el}">' + blob(json.load(f)) + "</script>"
    if csp_ds is not None:
        embed += '<script type="application/json" id="embedded-cspmeta">' + blob(csp_meta) + "</script>"
        embed += '<script type="application/json" id="embedded-csp">' + blob(csp_ds) + "</script>"
    embed += (""
             + f"<script>window.REPORT_PRESET = {json.dumps(preset)};</script>")
    with open(out, "w") as f:
        f.write(PAGE_SHELL.format(embed + page))
    return out

# ---------------------------------------------------------------- CLI

def main():
    p = argparse.ArgumentParser(description="Query data.police.uk crime and outcome data.")
    sub = p.add_subparsers(dest="cmd", required=True)
    sub.add_parser("forces", help="list police forces")
    sc = sub.add_parser("categories", help="list crime categories")
    sc.add_argument("--month", default=None)
    sub.add_parser("dates", help="list months with data available")
    sv = sub.add_parser("serve", help="open the explorer (all forces) in your browser")
    sv.add_argument("--port", type=int, default=8765)
    sv.add_argument("--data", default=os.path.join(HERE, "web", "data.json"))
    sv.add_argument("--no-browser", action="store_true")
    rp = sub.add_parser("report", help="write a self-contained HTML report for a force or all forces")
    rp.add_argument("--force", help="force id or name; omit for an all-forces report")
    rp.add_argument("--from", dest="start", help="YYYY-MM (default: 12 months before the latest)")
    rp.add_argument("--to", dest="end", help="YYYY-MM (default: latest month)")
    rp.add_argument("--csp", help="Community Safety Partnership name or code, e.g. Norwich (needs csps.json and csp_data.json)")
    rp.add_argument("--view", choices=["national", "compare", "force", "csp"], help="page to open on")
    rp.add_argument("--data", default=os.path.join(HERE, "web", "data.json"))
    rp.add_argument("--out", required=True)

    q = sub.add_parser("query", help="crime & outcome summary for a force and date range")
    q.add_argument("--force", required=True, help="force id or name, e.g. norfolk")
    q.add_argument("--from", dest="start", required=True, help="YYYY-MM")
    q.add_argument("--to", dest="end", required=True, help="YYYY-MM")
    q.add_argument("--category", action="append",
                   help="crime category id (repeatable), e.g. burglary; default all")
    q.add_argument("--include-asb", action="store_true",
                   help="count anti-social behaviour within recorded crime")
    q.add_argument("--view", choices=["all", "crimes", "outcomes", "overview"], default="all")
    q.add_argument("--html", help="write an HTML report to this path")
    q.add_argument("--csv", help="write crime-level rows to this CSV path")
    q.add_argument("--json", help="write the summary as JSON to this path")
    q.add_argument("--workers", type=int, default=8)
    a = p.parse_args()

    if a.cmd == "forces":
        print_table(["id", "name"], [[f["id"], f["name"]] for f in api("forces", cache=False)])
        return
    if a.cmd == "serve":
        serve(a.port, a.data, not a.no_browser)
        return
    if a.cmd == "report":
        print("Report written:", build_report(a.data, a.out, a.force, a.start, a.end, a.view, a.csp))
        return
    if a.cmd == "dates":
        print("\n".join(d["date"] for d in api("crimes-street-dates", cache=False)))
        return
    if a.cmd == "categories":
        month = a.month or api("crimes-street-dates", cache=False)[0]["date"]
        print_table(["id", "name"], [[k, v] for k, v in category_names(month).items()])
        return

    force = resolve_force(a.force)
    months = months_between(a.start, a.end)
    available = {d["date"] for d in api("crimes-street-dates", cache=False)}
    missing = [m for m in months if m not in available]
    if missing:
        sys.exit(f"No data published for: {', '.join(missing)}. Run 'dates' to see available months.")
    names = category_names(months[-1])
    if a.category:
        bad = [c for c in a.category if c not in names]
        if bad:
            sys.exit(f"Unknown category: {', '.join(bad)}. Run 'categories' to list them.")

    sys.stderr.write(f"Fetching {force['name']} for {months[0]}..{months[-1]}\n")
    crimes = fetch_force_crimes(force["id"], months, a.workers)
    s = summarise(crimes, months, set(a.category) if a.category else None, a.include_asb)
    print_report(s, force, names, a.view)

    if a.csv:
        write_csv(a.csv, s["crimes"], names)
        print(f"CSV written: {a.csv}")
    if a.html:
        write_html(a.html, s, force, names)
        print(f"HTML report written: {a.html}")
    if a.json:
        out = {k: v for k, v in s.items() if k != "crimes"}
        out["force"] = force
        with open(a.json, "w") as f:
            json.dump(out, f, indent=2, default=dict)
        print(f"JSON written: {a.json}")


if __name__ == "__main__":
    main()
