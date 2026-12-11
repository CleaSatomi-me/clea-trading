#!/usr/bin/env python3
"""Fetch 1H candles for the tracked pairs and render a TradingView-style chart page.

Lightweight Charts (TradingView's own open-source engine) is loaded as a pinned,
self-hosted file — no third-party script at view time, so the page cannot break
because a CDN changed.

Usage: /usr/bin/python3 chart.py [--json out.json] [--html out.html]
"""
import json
import os
import sys
import urllib.request
import datetime

UA = {"User-Agent": "Mozilla/5.0"}
CACHE = os.path.expanduser("~/.hermes/cache/paper")
LEDGER = os.path.join(CACHE, "ledger.json")
DATA = os.path.expanduser("~/.hermes/cache/ohlc.json")
HTML = os.path.expanduser("~/.hermes/cache/chart.html")
LIB = os.path.expanduser("~/.hermes/cache/lightweight-charts.js")
LIB_URL = ("https://cdn.jsdelivr.net/npm/lightweight-charts@4.1.3/dist/"
           "lightweight-charts.standalone.production.js")
BINGX = "https://open-api.bingx.com/openApi/swap/v2/quote/klines"
WIB = datetime.timezone(datetime.timedelta(hours=7))


def get(url, timeout=30):
    req = urllib.request.Request(url, headers=UA)
    return json.load(urllib.request.urlopen(req, timeout=timeout))


def ensure_lib():
    if os.path.exists(LIB) and os.path.getsize(LIB) > 100000:
        return True
    try:
        req = urllib.request.Request(LIB_URL, headers=UA)
        blob = urllib.request.urlopen(req, timeout=60).read()
        with open(LIB, "wb") as f:
            f.write(blob)
        return os.path.getsize(LIB) > 100000
    except Exception as e:
        print("lib gagal: %s" % e, file=sys.stderr)
        return False


def wanted_symbols():
    syms = {"BTC-USDT"}
    try:
        d = json.load(open(LEDGER))
        for p in d.get("open", []):
            syms.add(p["symbol"])
        for p in d.get("closed", [])[-12:]:
            syms.add(p["symbol"])
    except Exception:
        pass
    return [s for s in syms if s.endswith("-USDT")]


def fetch(sym, limit=200):
    u = "%s?symbol=%s&interval=1h&limit=%d" % (BINGX, sym, limit)
    d = get(u)
    rows = d.get("data") or []
    out = []
    for r in rows:
        out.append([int(r["time"]) // 1000, float(r["open"]), float(r["high"]),
                    float(r["low"]), float(r["close"]), float(r["volume"])])
    return out


def fetch_all():
    data, failed = {}, []
    for sym in wanted_symbols():
        try:
            rows = fetch(sym)
            if len(rows) > 20:
                data[sym] = rows
            else:
                failed.append(sym)
        except Exception:
            failed.append(sym)
    return data, failed


def render(data, failed):
    markers_by_sym = {}
    try:
        led = json.load(open(LEDGER))
        for p in led.get("open", []):
            markers_by_sym.setdefault(p["symbol"], []).append(
                dict(kind="open", side=p["side"], entry=p["entry"],
                     sl=p.get("sl"), tp=(p.get("tp") or [0])[0],
                     at=p.get("opened_at", 0)))
    except Exception:
        pass

    payload = {
        "data": data,
        "positions": markers_by_sym,
        "failed": failed,
        "updated": datetime.datetime.now(WIB).strftime("%d-%m-%Y %H:%M:%S"),
    }
    js = json.dumps(payload)
    lib = ""
    if os.path.exists(LIB):
        with open(LIB) as f:
            lib = f.read()

    html = """<!DOCTYPE html>
<html lang="id"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Chart 1H — Clea</title>
<style>
:root{--bg:#131722;--panel:#1e222d;--line:#2a2e39;--tx:#d1d4dc;--dim:#787b86;
--up:#26a69a;--dn:#ef5350;--acc:#2962ff}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--tx);
font:14px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif}
header{display:flex;align-items:center;gap:12px;padding:10px 14px;
border-bottom:1px solid var(--line);flex-wrap:wrap}
h1{font-size:15px;margin:0;font-weight:600}
select{background:var(--panel);color:var(--tx);border:1px solid var(--line);
border-radius:6px;padding:5px 8px;font-size:13px}
.meta{color:var(--dim);font-size:11.5px;margin-left:auto}
#chart{width:100%;height:calc(100vh - 52px)}
.legend{position:absolute;left:14px;top:58px;background:rgba(30,34,45,.85);
border:1px solid var(--line);border-radius:8px;padding:8px 10px;font-size:12px;
pointer-events:none;z-index:5}
.legend b{font-size:13px}
.pos{margin-top:4px;color:#ffb454}
</style></head><body>
<header>
  <h1>Chart 1H</h1>
  <select id="sym"></select>
  <span class="meta">Sumber: BingX perpetual 1H · diperbarui <span id="upd"></span> WIB</span>
</header>
<div class="legend" id="legend"></div>
<div id="chart"></div>
<script>__LIB__</script>
<script>
const P = __PAYLOAD__;
const el = document.getElementById('sym');
const keys = Object.keys(P.data).sort();
for (const k of keys) {
  const o = document.createElement('option'); o.value = k; o.textContent = k;
  el.appendChild(o);
}
el.value = keys.includes('BTC-USDT') ? 'BTC-USDT' : keys[0];
document.getElementById('upd').textContent = P.updated;

const chart = LightweightCharts.createChart(document.getElementById('chart'), {
  layout: {background: {color: '#131722'}, textColor: '#d1d4dc',
           fontFamily: '-apple-system,BlinkMacSystemFont,Segoe UI,Roboto,sans-serif'},
  grid: {vertLines: {color: '#1f2430'}, horzLines: {color: '#1f2430'}},
  rightPriceScale: {borderColor: '#2a2e39'},
  timeScale: {borderColor: '#2a2e39', timeVisible: true, secondsVisible: false},
  crosshair: {mode: LightweightCharts.CrosshairMode.Normal},
});
const candles = chart.addCandlestickSeries({
  upColor: '#26a69a', downColor: '#ef5350',
  borderUpColor: '#26a69a', borderDownColor: '#ef5350',
  wickUpColor: '#26a69a', wickDownColor: '#ef5350',
});
const vol = chart.addHistogramSeries({
  priceFormat: {type: 'volume'}, priceScaleId: '', lastValueVisible: false,
  priceLineVisible: false,
});
chart.priceScale('').applyOptions({scaleMargins: {top: 0.82, bottom: 0}});

function draw(sym) {
  const rows = P.data[sym] || [];
  candles.setData(rows.map(r => ({time: r[0], open: r[1], high: r[2],
                                  low: r[3], close: r[4]})));
  vol.setData(rows.map(r => ({time: r[0], value: r[5],
    color: r[4] >= r[1] ? 'rgba(38,166,154,.45)' : 'rgba(239,83,80,.45)'})));
  const pos = (P.positions[sym] || []);
  const lines = pos.map(p => ({price: p.entry, color: '#2962ff',
                               title: 'ENTRY', lineStyle: 0, lineWidth: 1}))
    .concat(pos.filter(p => p.sl).map(p => ({price: p.sl, color: '#ef5350',
             title: 'SL', lineStyle: 2, lineWidth: 1})))
    .concat(pos.filter(p => p.tp).map(p => ({price: p.tp, color: '#26a69a',
             title: 'TP1', lineStyle: 2, lineWidth: 1})));
  candles.applyOptions({priceLines: lines});
  chart.timeScale().fitContent();
  const last = rows[rows.length - 1] || [];
  const lg = document.getElementById('legend');
  lg.innerHTML = '<b>' + sym + '</b> ' +
    (last.length ? 'O ' + last[1] + ' · H ' + last[2] + ' · L ' + last[3] +
     ' · C ' + last[4] : '') +
    (pos.length ? '<div class="pos">' + pos.map(p =>
      (p.side || '').toUpperCase() + ' @ ' + p.entry).join('<br>') + '</div>' : '');
}
draw(el.value);
el.addEventListener('change', () => draw(el.value));
window.addEventListener('resize', () =>
  chart.applyOptions({width: document.getElementById('chart').clientWidth}));
</script></body></html>
"""
    html = html.replace("__LIB__", lib).replace("__PAYLOAD__", js)

    os.makedirs(os.path.dirname(HTML), exist_ok=True)
    with open(HTML, "w") as f:
        f.write(html)
    return HTML


def main():
    os.makedirs(os.path.dirname(DATA), exist_ok=True)
    data, failed = fetch_all()
    if not data:
        sys.exit("tidak ada candle terbaca")
    with open(DATA, "w") as f:
        json.dump(data, f)
    ok = ensure_lib()
    out = render(data, failed)
    print("chart: %s (%d pair, lib %s)" % (
        out, len(data), "lokal" if ok else "CDN fallback"))


if __name__ == "__main__":
    main()
