#!/usr/bin/env python3
"""Render a TradingView chart page for the tracked pairs.

Uses TradingView's own embeddable widget, so candles, indicators, drawing tools
and crosshair behave exactly like tradingview.com — no re-implementation. The
widget talks to TradingView's data feed directly, so the page keeps updating in
the browser with no cron and no local data.

Symbols are prefixed BINGX: and suffixed .P -- without .P TradingView serves the
spot market, which is a different book from the perpetual the paper ledger
trades against.

Each symbol picked from the select becomes its own tab with its own live chart.
Picking a symbol that already has a tab focuses that tab instead of adding a
duplicate. Tabs are hidden with CSS, never rebuilt, so hand drawings survive a
switch away and back.

Usage: /usr/bin/python3 chart_tv.py  ->  ~/.hermes/cache/chart.html
"""
import json
import os

CACHE = os.path.expanduser("~/.hermes/cache/paper")
LEDGER = os.path.join(CACHE, "ledger.json")
OUT = os.path.expanduser("~/.hermes/cache/chart.html")

# Always worth a glance; the widget lets the viewer switch to any other symbol.
MAJORS = ["BTC-USDT", "ETH-USDT", "SOL-USDT", "BNB-USDT", "XRP-USDT"]

HTML = """<!DOCTYPE html>
<html lang="id"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Chart realtime - Clea</title>
<style>
:root{--bg:#131722;--panel:#1e222d;--line:#2a2e39;--tx:#d1d4dc;--dim:#787b86;
--acc:#2962ff}
*{box-sizing:border-box}
html,body{margin:0;height:100%;background:var(--bg);color:var(--tx);
font:14px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif}
body{display:flex;flex-direction:column;overflow:hidden}
header{display:flex;align-items:center;gap:10px;padding:7px 10px;
border-bottom:1px solid var(--line);flex:0 0 auto}
h1{font-size:14px;margin:0;font-weight:600;white-space:nowrap}
/* One row, one control. The old nav wrapped every open position into buttons --
   55 pairs became 6-7 rows on a phone and pushed the chart off the first screen.
   A select holds the same list in a single line at any width, and a native
   picker beats 55 tiny tap targets regardless. */
#pairs{background:var(--panel);color:var(--tx);border:1px solid var(--line);
border-radius:6px;padding:5px 8px;font-size:13px;font-family:inherit;
max-width:210px;flex:1 1 auto;min-width:0;cursor:pointer}
#pairs:focus{outline:1px solid var(--acc);border-color:var(--acc)}
button{background:var(--panel);color:var(--tx);border:1px solid var(--line);
border-radius:6px;padding:4px 10px;font-size:12.5px;cursor:pointer;
font-family:inherit}
button:hover{border-color:#3a4050}
button.on{background:var(--acc);border-color:var(--acc);color:#fff}
button.pos{border-color:#5c3d00;color:#ffb454}
.meta{color:var(--dim);font-size:11px;margin-left:auto;text-align:right;
line-height:1.3;white-space:nowrap;display:flex;align-items:center;gap:9px}
.meta a{white-space:nowrap}
@media(max-width:520px){
  .m1{display:none}          /* the pair name already says which market */
  h1{font-size:13px}
  #pairs{max-width:none;font-size:13.5px;padding:6px 8px}
}
a{color:var(--acc);text-decoration:none}
/* Tab strip: one scrolling row, never a wrap. A wrapped strip on a phone ate
   the chart's height; now it costs a fixed ~36px and the rest is candles. */
#tabbar{flex:0 0 auto;display:flex;align-items:center;padding:4px 8px;
border-bottom:1px solid var(--line);overflow-x:auto;overflow-y:hidden;
-webkit-overflow-scrolling:touch;scrollbar-width:none;white-space:nowrap}
#tabbar::-webkit-scrollbar{display:none}
#tabs{display:flex;align-items:center;gap:6px;flex:0 0 auto}
#arsip{margin-left:auto;flex:0 0 auto;color:#9fb0cc;text-decoration:none;
font-size:12px;padding:5px 9px;border:1px solid #2a3345;border-radius:8px}
#arsip:hover{color:#fff;border-color:var(--acc)}
.tab{display:inline-flex;align-items:center;gap:7px;flex:0 0 auto;
background:var(--panel);color:var(--dim);border:1px solid var(--line);
border-radius:6px;padding:4px 6px 4px 9px;font-size:12.5px;line-height:1.25;
font-family:inherit;cursor:pointer;white-space:nowrap;user-select:none}
.tab.active{color:#fff;background:#243b7d;border-color:var(--acc)}
.tab .x{display:inline-flex;align-items:center;justify-content:center;
width:16px;height:16px;border-radius:4px;color:var(--dim);font-size:14px;
line-height:1}
.tab.active .x{color:#c9d4f5}
.tab .x:hover,.tab.active .x:hover{background:#3a4050;color:#fff}
/* Panes stack on top of each other; only the active one is displayed and each
   carries an explicit pixel size (see sizePane in the script). */
#tv{position:relative;width:100%;flex:1 1 auto;min-height:0;overflow:hidden}
.pane{position:absolute;left:0;top:0;display:none;overflow:hidden}
.pane.on{display:block}
.pane>div{width:100%;height:100%}
/* Drawing tools are hidden by default on narrow screens to give the candles
   room, but hiding them with no way back turned a usable chart into a
   read-only picture. This toggle restores them; it only appears where the
   declutter is active, because on desktop the rail is always there. */
#draw{display:none;background:var(--panel);color:var(--tx);border:1px solid var(--line);
border-radius:6px;padding:5px 9px;font-size:12.5px;font-family:inherit;cursor:pointer;
white-space:nowrap;flex:0 0 auto}
#draw:hover{border-color:#3a4050}
#draw.on{background:var(--acc);border-color:var(--acc);color:#fff}
@media(max-width:759px){#draw{display:inline-block}}
</style></head><body>
<header>
  <h1>Chart</h1>
  <select id="pairs" aria-label="Pilih pair"></select>
  <button id="draw" type="button" aria-pressed="false" title="Alat gambar">✏️</button>
  <div class="meta">
    <span class="m1">BingX perp &middot; live</span>
    <a href="./index.html">&larr; dashboard</a>
  </div>
</header>
<div id="tabbar" aria-label="Tab chart"><div id="tabs" role="tablist"></div>
<a id="arsip" href="./setups.html" title="Arsip screenshot setup">Arsip ↗</a></div>
<div id="tv"></div>
<script src="https://s3.tradingview.com/tv.js"></script>
<script>
// pairs come from the ledger: majors first, then anything with an open position
const MAJORS = __MAJORS__;
const OPEN = __OPEN__;
const sel = document.getElementById('pairs');
// Open positions first (they are what you came to look at), majors after.
// Deduped because a major can also be an open position, and a repeated option
// would silently select the first match and look like the pick did nothing.
const all = [...new Set([...OPEN, ...MAJORS])];
// Embedded mode: the dashboard shows this page in an iframe and needs it to be
// just the chart -- no header, no nav, no tabs, no margins. Query params also
// pick the symbol so the iframe can open on whatever is interesting.
const P = new URLSearchParams(location.search);
const EMBED = P.get('embed') === '1';
const PICK = P.get('sym');
if (EMBED) {
  document.documentElement.classList.add('embed');
  document.body.classList.add('embed');
  // Only the page header goes away in embed mode. The tab strip MUST stay:
  // hiding it too left the dashboard showing a single BTC chart with no way to
  // pick another pair, which is exactly what "where are the new tabs?" meant.
  const st = document.createElement('style');
  st.textContent = 'header{display:none!important}'
    + '#tabbar{padding:3px 4px!important;border-bottom:1px solid var(--line)}'
    + 'body{padding:0!important}'
    // The pair picker lived in the header, so move it into the strip: without
    // it the dashboard could show tabs but never create a new one.
    + '#pairs.mini{flex:0 0 auto;max-width:118px;font-size:12px;padding:3px 5px}';
  document.head.appendChild(st);
  const bar = document.getElementById('tabbar');
  const selEl = document.getElementById('pairs');
  if (bar && selEl) {
    selEl.classList.add('mini');
    bar.insertBefore(selEl, document.getElementById('arsip'));
  }
}

let cur = null;        // symbol of the visible tab
let widget = null;     // widget of the visible tab (the DRAW toggle rebuilds it)
const TABS = [];       // [{sym, pane, inner, widget}] in tab-bar order
const tv = document.getElementById('tv');
const tabsEl = document.getElementById('tabs');

// Tab label: the pair without the quote suffix, bulleted when money is on it.
const label = sym => (OPEN.includes(sym) ? '\\u2022 ' : '') + sym.replace('-USDT', '');

function tabFor(sym) {
  return TABS.find(t => t.sym === sym);
}

// Tab state lives in sessionStorage (not localStorage): a reload keeps the tabs,
// a new browser session starts clean. Same pattern as clea_draw.
function persist() {
  // In the dashboard (embed) the tab strip is visible, so tabs must survive a
  // dashboard reload too -- only the active symbol is remembered.
  try {
    sessionStorage.setItem('clea_tabs',
      JSON.stringify({tabs: TABS.map(t => t.sym), active: cur}));
  } catch (e) { /* private mode / quota: tabs still work this page-load */ }
}
function restore() {
  try {
    const s = JSON.parse(sessionStorage.getItem('clea_tabs') || 'null');
    return (s && Array.isArray(s.tabs)) ? s : null;
  } catch (e) { return null; }
}

function drawTabs() {
  tabsEl.textContent = '';
  TABS.forEach(t => {
    const b = document.createElement('div');
    b.className = 'tab' + (t.sym === cur ? ' active' : '');
    b.dataset.sym = t.sym;
    b.setAttribute('role', 'tab');
    b.setAttribute('aria-selected', t.sym === cur ? 'true' : 'false');
    b.tabIndex = 0;
    const n = document.createElement('span');
    n.textContent = label(t.sym);
    const x = document.createElement('span');
    x.className = 'x';
    x.setAttribute('role', 'button');
    x.setAttribute('aria-label', 'Tutup tab ' + label(t.sym));
    x.textContent = '\\u00d7';
    // Stop both events: a tap on the close control must not also select the tab.
    x.onpointerdown = ev => ev.stopPropagation();
    x.onclick = ev => { ev.stopPropagation(); closeTab(t.sym); };
    b.appendChild(n);
    b.appendChild(x);
    b.onclick = () => showTab(t.sym);
    b.onkeydown = ev => {
      if (ev.key === 'Enter' || ev.key === ' ') { ev.preventDefault(); showTab(t.sym); }
      if (ev.key === 'Delete' || ev.key === 'Backspace') { ev.preventDefault(); closeTab(t.sym); }
    };
    tabsEl.appendChild(b);
    // Keep the active tab reachable when the strip scrolls on a phone.
    if (t.sym === cur) b.scrollIntoView({inline: 'nearest', block: 'nearest'});
  });
}

// Every pane is absolutely positioned over #tv and gets an explicit pixel size.
// autosize:true measures 0px inside a display:none box, so a tab hidden while
// another one is shown would come back collapsed. An explicit size plus a
// resize ping on activation keeps the canvas real in both directions.
function sizePane(t) {
  const r = tv.getBoundingClientRect();
  const w = Math.max(1, Math.floor(r.width));
  const h = Math.max(1, Math.floor(r.height));
  t.pane.style.width = w + 'px';
  t.pane.style.height = h + 'px';
  const f = t.pane.querySelector('iframe');
  if (f) { f.style.width = '100%'; f.style.height = '100%'; }
  return {w, h};
}

let uid = 0;
// Creates the widget for one tab. The pane must already be visible and sized:
// the free tv.js widget reads hide_side_toolbar/hide_legend at construction only.
function buildWidget(t) {
  sizePane(t);
  t.inner.textContent = '';
  const holder = document.createElement('div');
  holder.id = 'tvw' + (++uid);
  holder.style.width = '100%';
  holder.style.height = '100%';
  t.inner.appendChild(holder);
  // On a phone the chart box is only ~330x320px. Measured: the symbol/EMA legend
  // block (~140x112px) is painted straight over the candles, and the drawing
  // rail costs ~30px of width. The legend only repeats what the price scale
  // already shows, so it goes unconditionally when space is tight; the rail is
  // a real tool and is handled by DRAW instead.
  // Keyed on the live viewport, not on EMBED: inside an iframe innerWidth IS the
  // frame width, which is the only thing that actually limits the candles.
  const COMPACT = window.innerWidth < 760;
  t.widget = new TradingView.widget({
    container_id: holder.id,
    symbol: 'BINGX:' + t.sym.replace('-', '') + '.P',
    interval: '60',
    theme: 'dark',
    style: '1',
    locale: 'id',
    timezone: 'Asia/Jakarta',
    autosize: true,
    // The legend costs ~140x112px painted over the candles, so it stays hidden
    // when space is tight. The rail is the only way to draw, so it follows DRAW.
    hide_side_toolbar: COMPACT && !DRAW,
    hide_legend: COMPACT,
    hide_volume: false,
    allow_symbol_change: true,
    withdateranges: true,
    details: false,
    disabled_features: ['use_localstorage_for_settings'],
    // EMA 7/21/50 -- the same triplet hourly_signal_scan_v2.py uses for bias
    // (ema(C,7), ema(C,21), ema(C,50)). inputs:{length} is the only working
    // override in the free tv.js widget; colour overrides are ignored, so all
    // three draw in the default blue. Change colour per line via the indicator
    // settings in the widget itself.
    studies: [
      {id: 'MAExp@tv-basicstudies', inputs: {length: 7}},
      {id: 'MAExp@tv-basicstudies', inputs: {length: 21}},
      {id: 'MAExp@tv-basicstudies', inputs: {length: 50}},
    ],
  });
  return t.widget;
}

// Bring one tab to the front. Existing widgets are only shown, never re-created
// -- re-creating destroys the user's drawings.
function showTab(sym) {
  const t = tabFor(sym);
  if (!t) return;
  cur = sym;
  TABS.forEach(x => {
    const on = x === t;
    x.pane.classList.toggle('on', on);
    x.pane.style.display = on ? 'block' : 'none';
  });
  sizePane(t);
  if (!t.widget) buildWidget(t);      // lazy: first view only
  widget = t.widget;
  sel.value = sym;
  drawTabs();
  persist();
  // TradingView re-measures on window resize. One rAF after the pane becomes
  // visible is enough for the hidden-then-shown case.
  requestAnimationFrame(() => {
    window.dispatchEvent(new Event('resize'));
    sizePane(t);
  });
}

// Add (or focus) a tab. Returns the tab record.
function openTab(sym, activate) {
  let t = tabFor(sym);
  if (!t) {
    const pane = document.createElement('div');
    pane.className = 'pane';
    pane.dataset.sym = sym;
    const inner = document.createElement('div');
    inner.style.width = '100%';
    inner.style.height = '100%';
    pane.appendChild(inner);
    tv.appendChild(pane);
    t = {sym: sym, pane: pane, inner: inner, widget: null};
    TABS.push(t);
  }
  if (activate === false) {
    drawTabs();
    persist();
  } else {
    showTab(sym);
  }
  return t;
}

// Close one tab. A neighbour takes over; the strip is never allowed to empty.
function closeTab(sym) {
  const i = TABS.findIndex(t => t.sym === sym);
  if (i < 0) return;
  const wasActive = cur === sym;
  TABS[i].pane.remove();              // takes that tab's iframe with it
  TABS.splice(i, 1);
  if (!TABS.length) {
    // Last tab: fall back to the first symbol the page knows about.
    cur = null;
    openTab(all[0], true);
    return;
  }
  if (wasActive) showTab(TABS[Math.min(i, TABS.length - 1)].sym);
  else { drawTabs(); persist(); }
}

// Decluttering removed the drawing rail on narrow screens. Drawing still has to
// work, so it becomes a choice instead of a permanent loss: off by default
// (candles get the space), one tap brings the rail back. Remembered for the
// session so a reload does not silently undo the user's choice.
let DRAW = sessionStorage.getItem('clea_draw') === '1';
const drawBtn = document.getElementById('draw');
function syncDrawBtn() {
  drawBtn.classList.toggle('on', DRAW);
  drawBtn.setAttribute('aria-pressed', DRAW ? 'true' : 'false');
  drawBtn.title = DRAW ? 'Sembunyikan alat gambar' : 'Tampilkan alat gambar';
}
drawBtn.onclick = () => {
  DRAW = !DRAW;
  sessionStorage.setItem('clea_draw', DRAW ? '1' : '0');
  syncDrawBtn();
  // Legacy behaviour, explicit user action only: the free tv.js widget takes
  // hide_side_toolbar at construction time and has no runtime API, so the
  // visible tab is rebuilt. Other tabs keep their own widgets and drawings.
  const t = tabFor(cur);
  if (t) {
    buildWidget(t);
    widget = t.widget;
  }
};
syncDrawBtn();

all.forEach(sym => {
  const o = document.createElement('option');
  o.value = sym;
  // Bullet marks a pair that currently has money on it; the plain name is the
  // chart target. Prefix rather than suffix so it survives a narrow select.
  o.textContent = (OPEN.includes(sym) ? '\\u2022 ' : '') + sym.replace('-USDT', '');
  sel.appendChild(o);
});
// Picking a symbol ADDS a tab (or focuses the one that already exists).
sel.onchange = () => openTab(sel.value);

window.addEventListener('resize', () => {
  const t = tabFor(cur);
  if (t) sizePane(t);
});

// Initial tabs: sessionStorage list, then the deep link on top of it. A deep
// link must be the first and visible tab even after a previous session, so it
// is moved to the front instead of being appended.
// A deep link may name a symbol the dropdown does not offer: the archive tool
// (setup_shot.py) captures any pair, and the widget itself accepts any BINGX
// symbol. Unknown symbols simply render nothing and fail that capture's pixel
// check, which is the honest outcome -- silently substituting all[0] would
// archive the wrong chart under the right name.
const DEEP = PICK ? String(PICK).toUpperCase() : null;
(function init() {
  if (EMBED) {
    // Embed shows the tab strip, so restore what this browser session had and
    // prefix the deep-linked symbol instead of resetting to one tab every
    // dashboard reload.
    const saved = restore();
    let syms = saved ? [...new Set(saved.tabs.filter(s => all.includes(s)))] : [];
    if (DEEP) syms = [DEEP].concat(syms.filter(s => s !== DEEP));
    if (!syms.length) syms = [all[0]];
    syms.forEach(s => openTab(s, false));
    const want = DEEP || (saved && saved.active) || syms[0];
    showTab(syms.includes(want) ? want : syms[0]);
    return;
  }
  const saved = restore();
  let syms = saved ? [...new Set(saved.tabs.filter(s => all.includes(s)))] : [];
  const deep = DEEP;
  if (deep) syms = [deep].concat(syms.filter(s => s !== deep));
  if (!syms.length) syms = [all[0]];
  syms.forEach(s => openTab(s, false));
  const want = deep || (saved && saved.active) || syms[0];
  showTab(syms.includes(want) ? want : syms[0]);
})();
</script></body></html>
"""


def main():
    syms_open, majors = [], []
    try:
        led = json.load(open(LEDGER))
        seen = []
        for p in led.get("open", []):
            s = p.get("symbol")
            if s and s not in seen:
                seen.append(s)
        syms_open = seen
    except Exception:
        pass
    for m in MAJORS:
        if m not in syms_open:
            majors.append(m)

    html = HTML.replace("__MAJORS__", json.dumps(majors))
    html = html.replace("__OPEN__", json.dumps(syms_open))
    with open(OUT, "w") as f:
        f.write(html)
    print("chart: %s (%d posisi + %d major)" % (OUT, len(syms_open), len(majors)))


if __name__ == "__main__":
    main()
