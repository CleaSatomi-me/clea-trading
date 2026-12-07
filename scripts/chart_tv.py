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
header{display:flex;align-items:center;gap:10px;padding:8px 12px;
border-bottom:1px solid var(--line);flex-wrap:wrap;flex:0 0 auto}
h1{font-size:15px;margin:0;font-weight:600;white-space:nowrap}
nav{display:flex;gap:6px;flex-wrap:wrap}
button{background:var(--panel);color:var(--tx);border:1px solid var(--line);
border-radius:6px;padding:4px 10px;font-size:12.5px;cursor:pointer;
font-family:inherit}
button:hover{border-color:#3a4050}
button.on{background:var(--acc);border-color:var(--acc);color:#fff}
button.pos{border-color:#5c3d00;color:#ffb454}
.meta{color:var(--dim);font-size:11px;margin-left:auto;text-align:right;
line-height:1.3}
a{color:var(--acc);text-decoration:none}
#tv{width:100%;flex:1 1 auto;min-height:0}
</style></head><body>
<header>
  <h1>Chart realtime</h1>
  <nav id="nav"></nav>
  <div class="meta">
    BingX perpetual &middot; data live TradingView<br>
    EMA 7/21/50 &middot; warna ubah via menu indikator<br>
    <a href="./index.html">&larr; dashboard</a>
  </div>
</header>
<div id="tv"></div>
<script src="https://s3.tradingview.com/tv.js"></script>
<script>
// pairs come from the ledger: majors first, then anything with an open position
const MAJORS = __MAJORS__;
const OPEN = __OPEN__;
const nav = document.getElementById('nav');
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

function mount(sym) {
  cur = sym;
  document.getElementById('tv').innerHTML =
    '<div id="tvw" style="height:100%"></div>';
  widget = new TradingView.widget({
    container_id: 'tvw',
    symbol: 'BINGX:' + sym.replace('-', '') + '.P',
    interval: '60',
    theme: 'dark',
    style: '1',
    locale: 'id',
    timezone: 'Asia/Jakarta',
    autosize: true,
    hide_side_toolbar: false,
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
  document.querySelectorAll('#nav button').forEach(b =>
    b.classList.toggle('on', b.dataset.sym === sym));
}

all.forEach(sym => {
  const b = document.createElement('button');
  b.dataset.sym = sym;
  b.textContent = sym.replace('-USDT', '');
  if (OPEN.includes(sym)) b.classList.add('pos');
  b.onclick = () => mount(sym);
  nav.appendChild(b);
});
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
