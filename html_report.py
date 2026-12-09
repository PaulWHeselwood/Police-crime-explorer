"""Self-contained HTML report renderer for police_query.py."""
import html
import json

NO_OUTCOME = "No outcome recorded"


def build_data(s, force, names):
    months = s["months"]
    cats = [c for c, _ in s["by_cat"].most_common()]
    overall = s["overall"].most_common()
    outcome_order = [o for o, _ in overall]
    return {
        "force": force["name"],
        "months": months,
        "total": s["total"],
        "asb": s["asb_count"],
        "includeAsb": s["include_asb"],
        "crimeTypes": [{
            "id": c,
            "name": names.get(c, c),
            "monthly": [s["by_cat_month"][c][m] for m in months],
            "total": s["by_cat"][c],
        } for c in cats],
        "monthTotals": [s["month_tot"][m] for m in months],
        "outcomeOrder": outcome_order,
        "overall": [{"name": o, "n": n} for o, n in overall],
        "matrix": [{
            "name": names.get(c, c),
            "total": sum(s["outcomes"][c].values()),
            "cells": [s["outcomes"][c].get(o, 0) for o in outcome_order],
        } for c in cats if c in s["outcomes"]],
    }


TEMPLATE = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>__TITLE__</title>
<style>
:root{
  --bg:#f6f6f4; --surface:#ffffff; --text:#1d1d1b; --muted:#62625e; --line:#e3e3df;
  --bar:#2370cd; --bar-track:#eef0f3;
  --s0:#ffffff; --s1:#cce3fd; --s2:#9dc8f7; --s3:#6aabf1; --s4:#338ced; --s5:#2370cd; --s6:#1757ac; --s7:#0e3d7e;
}
@media (prefers-color-scheme: dark){
  :root:not([data-theme="light"]){
    --bg:#111111; --surface:#191919; --text:#ececea; --muted:#a3a39f; --line:#2c2c2a;
    --bar:#519ced; --bar-track:#242628;
    --s0:#191919; --s1:#0e3d7e; --s2:#0f4a96; --s3:#1757ac; --s4:#1b64be; --s5:#257de0; --s6:#519ced; --s7:#9dc8f7; color-scheme:dark;
  }
}
:root[data-theme="dark"]{
  --bg:#111111; --surface:#191919; --text:#ececea; --muted:#a3a39f; --line:#2c2c2a;
  --bar:#519ced; --bar-track:#242628;
  --s0:#191919; --s1:#0e3d7e; --s2:#0f4a96; --s3:#1757ac; --s4:#1b64be; --s5:#257de0; --s6:#519ced; --s7:#9dc8f7; color-scheme:dark;
}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--text);
  font:15px/1.45 system-ui,-apple-system,"Segoe UI",Roboto,sans-serif;}
.wrap{max-width:1120px;margin:0 auto;padding-block:28px 48px;padding-left:max(16px,env(safe-area-inset-left,0px));padding-right:max(16px,env(safe-area-inset-right,0px))}
h1{font-size:26px;margin:0 0 4px;letter-spacing:-.01em}
h2{font-size:18px;margin:0 0 4px}
.sub{color:var(--muted);margin:0 0 22px}
.note{color:var(--muted);font-size:13px;margin:4px 0 14px}
.tiles{display:grid;grid-template-columns:repeat(auto-fit,minmax(165px,1fr));gap:12px;margin-bottom:22px}
.tile{background:var(--surface);border:1px solid var(--line);border-radius:10px;padding:14px 16px}
.tile .k{color:var(--muted);font-size:13px}
.tile .v{font-size:26px;font-weight:650;margin-top:2px;font-variant-numeric:tabular-nums}
.tile .d{color:var(--muted);font-size:12.5px}
section{background:var(--surface);border:1px solid var(--line);border-radius:10px;padding:18px;margin-bottom:18px}
.scroll{overflow-x:auto;-webkit-overflow-scrolling:touch}
table{border-collapse:collapse;width:100%;font-variant-numeric:tabular-nums}
th,td{padding:7px 10px;border-bottom:1px solid var(--line);text-align:right;white-space:nowrap}
th{font-size:12.5px;color:var(--muted);font-weight:600}
th:first-child,td:first-child{text-align:left}
tr.total td{font-weight:650;border-bottom:none}
.barcell{width:32%;min-width:140px}
.bar{height:10px;background:var(--bar-track);border-radius:4px;overflow:hidden}
.bar>span{display:block;height:100%;background:var(--bar);border-radius:0 4px 4px 0}
.head{display:flex;justify-content:space-between;align-items:flex-start;gap:12px;flex-wrap:wrap}
.seg{display:inline-flex;border:1px solid var(--line);border-radius:8px;overflow:hidden}
.seg button{border:0;background:transparent;color:var(--text);padding:6px 12px;font:inherit;font-size:13px;cursor:pointer}
.seg button[aria-pressed="true"]{background:var(--text);color:var(--surface)}
.matrix th.o{white-space:normal;vertical-align:bottom;min-width:84px;max-width:110px;text-align:center;line-height:1.2}
.matrix td.c{text-align:center;padding:7px 6px;border:2px solid var(--surface);font-size:13px;cursor:default}
.matrix td.c.zero{color:var(--muted)}
.legend{display:flex;align-items:center;gap:8px;font-size:12.5px;color:var(--muted);margin-top:10px}
.legend .ramp{display:flex}
.legend .ramp i{width:22px;height:10px;display:block}
#tip{position:fixed;pointer-events:none;background:var(--text);color:var(--surface);padding:7px 10px;
  border-radius:6px;font-size:12.5px;line-height:1.35;opacity:0;transition:opacity .08s;max-width:260px;z-index:9}
footer{color:var(--muted);font-size:12.5px;margin-top:8px}
@media (max-width:600px){h1{font-size:22px} .barcell{min-width:90px}}
</style>
</head>
<body>
<div class="wrap">
  <h1 id="title"></h1>
  <p class="sub" id="subtitle"></p>
  <div class="tiles" id="tiles"></div>

  <section>
    <h2>Recorded crime by type</h2>
    <p class="note" id="basisNote"></p>
    <div class="scroll"><table id="crimeTable"></table></div>
  </section>

  <section>
    <h2>Outcome overview</h2>
    <p class="note">Latest outcome for every crime in the period, all crime types combined.</p>
    <div class="scroll"><table id="overallTable"></table></div>
  </section>

  <section>
    <div class="head">
      <div>
        <h2>Outcomes by crime type</h2>
        <p class="note">Each row is one crime type; shading shows the share of that type's crimes with each outcome.</p>
      </div>
      <div class="seg" role="group" aria-label="Show values as">
        <button data-mode="pct" aria-pressed="true">% of type</button>
        <button data-mode="n" aria-pressed="false">Count</button>
      </div>
    </div>
    <div class="scroll"><table class="matrix" id="matrix"></table></div>
    <div class="legend"><span>0%</span><span class="ramp" id="ramp"></span><span>100% of crime type</span></div>
  </section>

  <footer>Source: data.police.uk API (street-level crimes by neighbourhood plus crimes without a location,
  de-duplicated by crime id). Outcomes are the latest status at the time the data was published.
  Contains public sector information licensed under the Open Government Licence v3.0.</footer>
</div>
<div id="tip" role="tooltip"></div>
<script>
const D = __DATA__;
const fmt = n => n.toLocaleString('en-GB');
const pc = (n, d) => d ? (100 * n / d) : 0;
const pcs = (n, d) => pc(n, d).toFixed(1) + '%';
const esc = s => String(s).replace(/[&<>"]/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const mName = m => new Date(m + '-01T00:00:00').toLocaleString('en-GB', {month: 'short', year: 'numeric'});

document.getElementById('title').textContent = D.force;
const period = D.months.length > 1 ? `${mName(D.months[0])} – ${mName(D.months[D.months.length-1])}` : mName(D.months[0]);
document.getElementById('subtitle').textContent = `Recorded crime and outcomes, ${period} (${D.months.length} month${D.months.length>1?'s':''})`;
document.getElementById('basisNote').textContent = D.includeAsb
  ? 'Percentages are of all incidents, including anti-social behaviour.'
  : `Percentages are of recorded crime, excluding anti-social behaviour (${fmt(D.asb)} ASB incidents reported separately).`;

// Tiles
const topType = D.crimeTypes[0];
const outTot = D.overall.reduce((a, o) => a + o.n, 0);
const get = name => (D.overall.find(o => o.name === name) || {n: 0}).n;
const charged = ['Awaiting court outcome','Court result unavailable','Suspect charged as part of another case']
  .reduce((a, k) => a + get(k), 0);
const tiles = [
  ['Recorded crime', fmt(D.total), `avg ${fmt(Math.round(D.total / D.months.length))} per month`],
  ['Anti-social behaviour', fmt(D.asb), 'incidents, not counted above'],
  ['Largest crime type', pcs(topType.total, D.total), esc(topType.name)],
  ['No suspect identified', pcs(get('Investigation complete; no suspect identified'), outTot), 'investigation complete'],
  ['Unable to prosecute', pcs(get('Unable to prosecute suspect'), outTot), 'suspect identified'],
  ['Reached court stage', pcs(charged, outTot), 'awaiting, result unavailable or charged'],
];
document.getElementById('tiles').innerHTML = tiles.map(([k, v, d]) =>
  `<div class="tile"><div class="k">${k}</div><div class="v">${v}</div><div class="d">${d}</div></div>`).join('');

// Tooltip
const tip = document.getElementById('tip');
document.addEventListener('mousemove', e => {
  const t = e.target.closest('[data-tip]');
  if (!t) { tip.style.opacity = 0; return; }
  tip.innerHTML = t.dataset.tip;
  const r = tip.getBoundingClientRect();
  let x = e.clientX + 14, y = e.clientY + 14;
  if (x + r.width > innerWidth - 8) x = e.clientX - r.width - 14;
  if (y + r.height > innerHeight - 8) y = e.clientY - r.height - 14;
  tip.style.left = x + 'px'; tip.style.top = y + 'px'; tip.style.opacity = 1;
});

// Crime by type table
const maxShare = Math.max(...D.crimeTypes.map(c => c.total));
let h = '<thead><tr><th>Crime type</th>' + D.months.map(m => `<th>${mName(m)}</th>`).join('') +
  '<th>Total</th><th>% of total</th><th class="barcell"></th></tr></thead><tbody>';
for (const c of D.crimeTypes) {
  const tipTxt = `<b>${esc(c.name)}</b><br>${fmt(c.total)} crimes · ${pcs(c.total, D.total)} of recorded crime<br>` +
    D.months.map((m, i) => `${mName(m)}: ${fmt(c.monthly[i])}`).join('<br>');
  h += `<tr data-tip="${esc(tipTxt)}"><td>${esc(c.name)}</td>` + c.monthly.map(n => `<td>${fmt(n)}</td>`).join('') +
    `<td><b>${fmt(c.total)}</b></td><td>${pcs(c.total, D.total)}</td>` +
    `<td class="barcell"><div class="bar"><span style="width:${100 * c.total / maxShare}%"></span></div></td></tr>`;
}
h += `<tr class="total"><td>Total</td>` + D.monthTotals.map(n => `<td>${fmt(n)}</td>`).join('') +
  `<td>${fmt(D.total)}</td><td>100.0%</td><td></td></tr></tbody>`;
document.getElementById('crimeTable').innerHTML = h;

// Overall outcomes
const maxO = Math.max(...D.overall.map(o => o.n));
document.getElementById('overallTable').innerHTML =
  '<thead><tr><th>Outcome</th><th>Crimes</th><th>%</th><th class="barcell"></th></tr></thead><tbody>' +
  D.overall.map(o => `<tr data-tip="${esc(`<b>${esc(o.name)}</b><br>${fmt(o.n)} crimes · ${pcs(o.n, outTot)}`)}">` +
    `<td>${esc(o.name)}</td><td>${fmt(o.n)}</td><td>${pcs(o.n, outTot)}</td>` +
    `<td class="barcell"><div class="bar"><span style="width:${100 * o.n / maxO}%"></span></div></td></tr>`).join('') +
  `<tr class="total"><td>Total</td><td>${fmt(outTot)}</td><td>100.0%</td><td></td></tr></tbody>`;

// Matrix (heatmap)
const steps = ['--s1','--s2','--s3','--s4','--s5','--s6','--s7'];
document.getElementById('ramp').innerHTML = steps.map(s => `<i style="background:var(${s})"></i>`).join('');
function shade(p) {               // p in 0..100 -> step; non-linear so small shares stay visible
  if (p <= 0) return null;
  const idx = Math.min(steps.length - 1, Math.floor(Math.sqrt(p / 100) * steps.length));
  return idx;
}
function renderMatrix(mode) {
  let m = '<thead><tr><th>Crime type</th><th>Crimes</th>' +
    D.outcomeOrder.map(o => `<th class="o">${esc(o)}</th>`).join('') + '</tr></thead><tbody>';
  for (const r of D.matrix) {
    m += `<tr><td>${esc(r.name)}</td><td>${fmt(r.total)}</td>`;
    r.cells.forEach((n, i) => {
      const p = pc(n, r.total), s = shade(p);
      const ink = s === null ? '' : (isDark() ? (s >= 5 ? '#111' : '') : (s >= 4 ? '#fff' : ''));
      const style = s === null ? '' : `background:var(${steps[s]});${ink ? 'color:' + ink + ';' : ''}`;
      const val = n === 0 ? '–' : (mode === 'pct' ? (p < 0.1 ? '<0.1' : p.toFixed(1)) : fmt(n));
      const t = `<b>${esc(r.name)}</b><br>${esc(D.outcomeOrder[i])}<br>${fmt(n)} of ${fmt(r.total)} · ${pcs(n, r.total)}`;
      m += `<td class="c${n === 0 ? ' zero' : ''}" style="${style}" data-tip="${esc(t)}">${val}</td>`;
    });
    m += '</tr>';
  }
  document.getElementById('matrix').innerHTML = m + '</tbody>';
}
const isDark = () => document.documentElement.dataset.theme === 'dark' ||
  (!document.documentElement.dataset.theme && matchMedia('(prefers-color-scheme: dark)').matches);
let mode = 'pct';
document.querySelectorAll('.seg button').forEach(b => b.addEventListener('click', () => {
  mode = b.dataset.mode;
  document.querySelectorAll('.seg button').forEach(x => x.setAttribute('aria-pressed', x === b));
  renderMatrix(mode);
}));
renderMatrix(mode);
</script>
</body>
</html>
"""


def render(s, force, names):
    data = build_data(s, force, names)
    months = s["months"]
    title = f"{force['name']} Crime Report"
    return (TEMPLATE
            .replace("__TITLE__", html.escape(title))
            .replace("__DATA__", json.dumps(data).replace("</", "<\\/")))
