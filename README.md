# police_query: a quick query tool for data.police.uk

A command-line tool that only needs Python 3.8+ and its standard library. It builds force-level crime and outcome summaries from the
[data.police.uk API](https://data.police.uk/docs/).

## Online explorer

`docs/` is a static copy of the filter UI with a prebuilt Norfolk and Suffolk dataset
(October 2023 to September 2026). To publish it with GitHub Pages, go to **Settings → Pages**,
set the source to **Deploy from a branch**, and choose `main` / `docs`. To refresh or add
forces, rebuild `web/data.json` (see below), then copy it and `web/explorer.html` into `docs/`.

## Filter UI

```bash
python3 police_query.py serve      # opens http://127.0.0.1:8765 in your browser
```

Pick a force, a from/to month (or a quick range) and choose **Run query**. The tool
fetches live data from the API. After that, the crime-type chips and the anti-social
behaviour toggle filter instantly. A first query takes about 30 seconds for three months
of a mid-sized force, and longer for big forces or long ranges. Results are cached.

The hosted version of the same page reads a prebuilt `web/data.json` instead of the live API:

```bash
python3 build_dataset.py --force norfolk --force suffolk --from 2023-10 --to 2026-09 --out web/data.json
```

## Commands

```bash
python3 police_query.py forces        # list police forces (id + name)
python3 police_query.py categories    # list crime-type ids
python3 police_query.py dates         # months with published data

python3 police_query.py query --force norfolk --from 2026-01 --to 2026-03 \
    [--category burglary --category drugs]   # filter crime types (repeatable)
    [--view all|crimes|outcomes|overview]    # which tables to print
    [--include-asb]                          # count anti-social behaviour as crime
    [--html report.html] [--csv crimes.csv] [--json summary.json]
```

`--force` takes the force id (`norfolk`) or name (`"Norfolk Constabulary"`).

## What it shows

* **Crime by type**: volume per month, total and % of recorded crime
* **Outcome overview**: latest outcome across all crime types
* **Outcomes by crime type**: count and % for each outcome, per crime type
* `--html` writes a report you can share (tables, bars and an outcome heatmap; works in light and dark mode)
* `--csv` writes one row per crime (id, month, type, outcome, street, lat/long) for Excel

## How the figures are built

The API has no endpoint that returns every crime for a force. The tool fetches every
neighbourhood boundary for the force. It pulls street-level crimes for each boundary
and month, then adds crimes recorded with no location. Crimes are de-duplicated on
their id, because neighbourhood boundaries overlap. Responses are cached in `.cache/`,
so repeat queries are instant. Delete that folder to fetch fresh data.

## Caveats

* Anti-social behaviour is reported separately by default. It is not a notifiable crime and has no outcomes.
* Outcomes are the **latest status when the data was published**. Recent months show more
  "under investigation"/"awaiting court" outcomes, which change as cases progress.
* Street-level locations are anonymised to nearby points. Crimes right on a force border
  can occasionally fall in a neighbouring force's area, so totals may differ slightly
  from the bulk downloads at data.police.uk/data.
* The API serves roughly the last 36 months.
