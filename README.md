# police_query: a quick query tool for data.police.uk

Tools that only need Python 3.8+ and its standard library. They build crime and outcome reports
for every police force from [data.police.uk](https://data.police.uk/) (bulk archive and API).

## Police Crime Explorer (all forces)

`web/explorer.html` with `web/data.json` covers every force that publishes to police.uk
(November 2023 to October 2026, 17.8 million records). It has three report pages:

* **All forces:** totals, the monthly trend, crime by type with year-on-year change, outcome groups, and outcomes by crime type.
* **Compare forces:** a map of police force areas shaded low to high on a chosen measure, next to
  all forces ranked on the same measure (recorded crime, change on a year earlier, or each outcome
  group as a share of crimes or a number), plus trend small-multiples for every force. Select an
  area or a bar to open that force's report. **Compare** narrows the page to one force and its
  7 most similar forces (Home Office Most Similar Forces), with their similarity scores.
* **Force report:** one force against all forces: crime mix, outcome profile, indexed trend,
  and the full outcome breakdown, plus a comparison with its Home Office most similar forces
  (ranking, outcome profile against the 7 combined, and a summary table).

Filters for date range, crime types and anti-social behaviour apply to every page. **Show figures as**
switches every page between numbers and rates **per 1,000 people**.

### Population and map

`build_ons.py` fetches both from the Office for National Statistics and writes them beside the data:

* `population.json`: mid-year population estimates for each police force area (mid-2022 to
  mid-2025), built from the ONS local authority estimates on Nomis and the ONS lookup of local
  authorities to police force areas. Northern Ireland is the sum of its 11 council areas.
  Each month uses its own year's estimate, or the latest available.
* `forces_map.json`: police force area boundaries (ONS, December 2024, generalised), projected
  and simplified for the screen, with an enlarged London inset.

Run it again after each annual ONS population release (usually in the summer):

```bash
python3 build_ons.py --out docs && cp docs/population.json docs/forces_map.json web/
```

Without these files the explorer still works, with numbers only and no map.

### Most similar forces

`build_msf.py` downloads the Home Office [Most Similar Forces](https://www.gov.uk/government/publications/most-similar-forces)
groups (Annex B, published July 2026) and writes `msf.json`. Each force area in England and Wales
has its own group of the 7 force areas most similar to it on demographic, socio-economic and
environmental indicators, with a similarity score. The groups are not mutually exclusive, and the
City of London and Northern Ireland have none. Run it again when the Home Office publishes an update:

```bash
python3 build_msf.py --out docs && cp docs/msf.json web/
```

### HMICFRS performance levels

The force report ends with a section linking to HMICFRS's
[latest police performance levels](https://hmicfrs.justiceinspectorates.gov.uk/about-us/what-we-do/policing-performance-system/latest-police-performance-levels/)
page and to its reports on that force. The levels themselves (One to Four) are not held in the
tool yet, because the HMICFRS website blocks automated downloads. The page is ready to show each
force's level once the published table is added as data.

```bash
python3 police_query.py serve                                   # open the explorer locally
python3 police_query.py report --force norfolk --from 2026-01 --to 2026-03 --out norfolk.html
python3 police_query.py report --from 2025-11 --to 2026-10 --out all_forces.html   # all forces
python3 police_query.py report --view compare --out compare.html
```

### Exporting

Every page has **Export this page** buttons that save the current view, with its filters applied:

* **PDF report:** filter summary, headline figures, data warnings, charts, all tables (wide
  tables on landscape pages), page numbers and a data note.
* **Word (.docx):** the same content, with editable Word tables (heatmap shading kept), charts
  as images you can copy into your own report, and headings for Word's navigation pane.
* **Excel (.xlsx):** a summary sheet plus one sheet per table, with numbers stored as numbers.

Exports always use the light theme. The libraries (jsPDF, docx, SheetJS) load from public CDNs
the first time you export, so you need an internet connection.

`report` writes one self-contained HTML file with the data embedded. It opens from disk and
can be emailed or shared, and its filters still work. Examples are in `docs/reports/`, which
GitHub Pages serves at <https://paulwheselwood.github.io/Police-crime-explorer/reports/>.

`docs/` is a copy of the explorer for GitHub Pages: go to **Settings → Pages**, choose
**Deploy from a branch**, then `main` / `docs`. Copy `web/explorer.html` and `web/data.json`
into `docs/` (as `index.html` inside the page shell, see below) after updating the data.

### Keeping the data up to date

1. **Automatic (GitHub Action):** `.github/workflows/update-data.yml` runs every Monday (and on
   demand from the Actions tab → *Update crime data* → *Run workflow*). When data.police.uk has
   published a new month it runs the update below, rebuilds the two 12-month reports in
   `docs/reports/`, and commits the result, so the GitHub Pages site picks it up. Weeks with nothing
   new end without a commit. The Norfolk Q1 report is a fixed period and isn't rebuilt.
   The bulk-archive refresh (step 3) is still manual.
2. **Monthly (API), by hand:** `python3 update_dataset.py --data web/data.json --keep 36` adds any newly
   published months for every force (about 4,900 neighbourhood requests per month) and keeps a
   36-month window.
3. **Now and then (bulk archive):** download the latest archive from
   <https://data.police.uk/data/archive/> and run
   `python3 build_from_archive.py archive.zip --out web/data.json`. This refreshes outcomes for
   older months, which keep changing as cases progress, and attributes every crime to the force
   that recorded it.

API months can differ slightly from the archive. The API assigns crimes by map area, so a force
can pick up a few crimes recorded by a neighbour (for example, 860 vs 827 for the City of London
in October 2026).

### Data gaps

* **Greater Manchester Police** does not publish to police.uk and is not included.
* **British Transport Police** has no data after January 2025. Nottinghamshire and South Wales
  are missing October 2026. Dyfed-Powys (January to April 2024), Northumbria (January 2026),
  Gloucestershire (March 2026) and Devon & Cornwall (November 2023) are partial.
* The explorer treats any force-month below 60% of that force's median month as incomplete.
  It shows a warning, fades those bars, breaks the trend lines, and leaves those forces out of
  change comparisons. The all-forces change compares only forces with complete data in both periods.
* **Police Service of Northern Ireland** publishes crimes but no outcomes. It is left out of all-forces
  outcome figures and outcome rankings.
* Rates per 1,000 people use resident population. **British Transport Police** has none, so it has
  no rates and no area on the map. The **City of London** has very few residents for the number of
  people who work in or visit it, so its rates are far higher than anywhere else.
* Outcome groups (charged/court, out-of-court, no suspect, unable to prosecute, and so on) are
  this tool's grouping of the published outcome categories.

## Single-force query tool

The original API-based tools still work for a quick look at one force:

```bash
python3 build_dataset.py --force norfolk --force suffolk --from 2023-10 --to 2026-09 --out my_data.json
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
