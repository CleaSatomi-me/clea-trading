#!/usr/bin/env python3
"""Render a TradingView chart page for the tracked pairs.

Uses TradingView's own embeddable widget, so candles, indicators, drawing tools
and crosshair behave exactly like tradingview.com — no re-implementation. The
widget talks to TradingView's data feed directly, so the page keeps updating in
the browser with no cron and no local data.

Symbols are prefixed BINGX: and suffixed .P -- without .P TradingView serves the
spot market, which is a different book from the perpetual the paper ledger
trades against.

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
#tv{width:100%;flex:1 1 auto;min-height:0}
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
// just the chart -- no header, no nav, no margins. Query params also pick the
// symbol so the iframe can open on whatever is interesting.
const P = new URLSearchParams(location.search);
const EMBED = P.get('embed') === '1';
const PICK = P.get('sym');
if (EMBED) {
  document.documentElement.classList.add('embed');
  const st = document.createElement('style');
  st.textContent = 'header{display:none!important}body{padding:0!important}';
  document.head.appendChild(st);
}
let cur = null, widget = null;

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
  // Remount: the free tv.js widget takes hide_side_toolbar at construction time
  // only -- there is no runtime API to show the rail afterwards.
  mount(cur);
};
syncDrawBtn();

function mount(sym) {
  cur = sym;
  document.getElementById('tv').innerHTML =
    '<div id="tvw" style="height:100%"></div>';
  // On a phone the chart box is only ~330x320px. Measured: the symbol/EMA legend
  // block (~140x112px) is painted straight over the candles, and the drawing
  // rail costs ~30px of width. The legend only repeats what the price scale
  // already shows, so it goes unconditionally when space is tight; the rail is
  // a real tool and is handled by DRAW instead.
  // Keyed on the live viewport, not on EMBED: inside an iframe innerWidth IS the
  // frame width, which is the only thing that actually limits the candles.
  const COMPACT = window.innerWidth < 760;
  widget = new TradingView.widget({
    container_id: 'tvw',
    symbol: 'BINGX:' + sym.replace('-', '') + '.P',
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
  sel.value = sym;
}

all.forEach(sym => {
  const o = document.createElement('option');
  o.value = sym;
  // Bullet marks a pair that currently has money on it; the plain name is the
  // chart target. Prefix rather than suffix so it survives a narrow select.
  o.textContent = (OPEN.includes(sym) ? '\u2022 ' : '') + sym.replace('-USDT', '');
  sel.appendChild(o);
});
sel.onchange = () => mount(sel.value);
mount(all.includes(PICK) ? PICK : all[0]);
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
