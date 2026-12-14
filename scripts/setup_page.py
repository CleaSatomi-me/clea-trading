#!/usr/bin/env python3
"""Render the SETUP page: one tab per open position, candles plus its levels.

The dashboard answers "how am I doing"; this page answers "what is this trade".
Every open position gets a tab named after its symbol, and each tab draws the
actual setup on the candles: ENTRY, SL and TP1..TP3 as price lines, plus a
marker where the position was opened. That is the view worth archiving -- a
candle screenshot with no levels says nothing about the decision behind it.

Data comes from the same places the ledger does: BingX klines for candles, and
ledger.json for the positions themselves. No third-party script at view time:
Lightweight Charts is copied next to the page as a pinned local file.

Usage:
    setup_page.py                # write ~/.hermes/cache/setup.html
    setup_page.py --out x.html
"""
import argparse
import datetime
import json
import os
import sys
import urllib.request

UA = {"User-Agent": "Mozilla/5.0"}
CACHE = os.path.expanduser("~/.hermes/cache/paper")
LEDGER = os.path.join(CACHE, "ledger.json")
LIB = os.path.expanduser("~/.hermes/cache/lightweight-charts.js")
OUT = os.path.expanduser("~/.hermes/cache/setup.html")
BINGX = "https://open-api.bingx.com/openApi/swap/v2/quote/klines"
WIB = datetime.timezone(datetime.timedelta(hours=7))


def get(url, timeout=25):
    req = urllib.request.Request(url, headers=UA)
    return json.load(urllib.request.urlopen(req, timeout=timeout))


def fetch(sym, limit=220):
    u = "%s?symbol=%s&interval=1h&limit=%d" % (BINGX, sym, limit)
    rows = (get(u).get("data") or [])
    out = []
    for r in rows:
        out.append([int(r["time"]) // 1000, float(r["open"]), float(r["high"]),
                    float(r["low"]), float(r["close"]), float(r["volume"])])
    return out


def load_positions():
    """Newest position per symbol wins; one tab per symbol, not per lot."""
    try:
        d = json.load(open(LEDGER))
    except Exception as exc:
        print(f"setup_page: ledger unreadable: {exc}", file=sys.stderr)
        return {}
    best = {}
    for p in d.get("open", []):
        sym = p.get("symbol")
        if not sym:
            continue
        if sym not in best or p.get("opened_at", 0) > best[sym].get("opened_at", 0):
            best[sym] = p
    return best


def slim(p):
    tp = p.get("tp") or []
    entry = p.get("entry")
    sl = p.get("sl")
    rr = None
    if entry and sl and tp and tp[0]:
        risk = abs(entry - sl)
        if risk > 0:
            rr = round(abs(tp[0] - entry) / risk, 2)
    return {
        "side": p.get("side"),
        "entry": entry, "sl": sl, "sl_initial": p.get("sl_initial"),
        "tp": tp[:3],
        "qty": p.get("qty"), "risk": p.get("risk_usd"),
        "opened_at": p.get("opened_at"),
        "opened_wib": p.get("opened_wib"),
        "note": (p.get("note") or "")[:220],
        "rr": rr,
        "be": bool(p.get("be_moved")),
        "id": p.get("id"),
    }


HTML = """<!doctype html>
<html lang="id"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Setup - Clea</title>
<style>
:root{--bg:#131722;--panel:#1e222d;--line:#2a2e39;--tx:#d1d4dc;--dim:#787b86;
--up:#089981;--dn:#f23645;--acc:#2962ff;--entry:#f0b90b}
*{box-sizing:border-box}
html,body{height:100%}
body{margin:0;background:var(--bg);color:var(--tx);display:flex;flex-direction:column;
font:13px/1.45 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif}
#top{flex:0 0 auto;display:flex;align-items:center;gap:8px;padding:6px 8px;
border-bottom:1px solid var(--line);overflow:hidden}
#tabs{display:flex;gap:6px;overflow-x:auto;scrollbar-width:none;flex:1 1 auto;
white-space:nowrap;padding:1px 0}
#tabs::-webkit-scrollbar{display:none}
.tab{flex:0 0 auto;display:inline-flex;align-items:center;gap:6px;background:var(--panel);
color:var(--dim);border:1px solid var(--line);border-radius:6px;padding:4px 7px;
font-size:12.5px;cursor:pointer;user-select:none}
.tab .side{font-weight:700;font-size:10.5px;letter-spacing:.3px}
.tab .side.long{color:var(--up)}
.tab .side.short{color:var(--dn)}
.tab.active{background:#243b7d;border-color:var(--acc);color:#fff}
.tab .x{display:inline-flex;align-items:center;justify-content:center;width:15px;
height:15px;border-radius:4px;color:var(--dim);font-size:13px;line-height:1}
.tab .x:hover{background:#3a4050;color:#fff}
a.btn{flex:0 0 auto;color:#9fb0cc;text-decoration:none;font-size:12px;padding:5px 9px;
border:1px solid #2a3345;border-radius:7px}
a.btn:hover{color:#fff;border-color:var(--acc)}
#legend{flex:0 0 auto;display:flex;align-items:center;gap:10px;padding:5px 10px;
border-bottom:1px solid var(--line);font-size:11.5px;color:var(--dim);flex-wrap:wrap}
#legend b{color:var(--tx);font-size:12.5px}
.kv{display:flex;gap:4px;align-items:baseline}
.kv i{font-style:normal;color:var(--dim)}
.kv span{color:var(--tx);font-variant-numeric:tabular-nums}
.e{color:var(--entry)!important}.s{color:var(--dn)!important}.t{color:var(--up)!important}
#wrap{position:relative;flex:1 1 auto;min-height:0}
.pane{position:absolute;inset:0;display:none}
.pane.on{display:block}
#empty{padding:40px 16px;color:var(--dim);text-align:center}
@media(max-width:520px){#legend{font-size:11px;gap:7px}}
</style></head><body>
<div id="top"><div id="tabs"></div>
<a class="btn" href="./tv.html" title="Chart TradingView bebas">Chart TV &#8599;</a>
<a class="btn" href="./setups.html" title="Arsip setup">Arsip &#8599;</a></div>
<div id="legend"></div>
<div id="wrap"></div>
<div id="empty" hidden>Belum ada posisi terbuka, jadi belum ada setup untuk ditampilkan.</div>
<script>__LIB__</script>
<script>
const DATA = __DATA__;
const ORDER = __ORDER__;
const LV = {entry:'#f0b90b', sl:'#f23645', tp:'#089981'};
const tabsEl = document.getElementById('tabs');
const wrapEl = document.getElementById('wrap');
const legEl = document.getElementById('legend');
const panes = {};   // sym -> {el, chart, series}
let cur = null;

// Embed mode: the dashboard frame shows the tabs, so only the outer chrome goes.
// Shot mode (the archive tool) hides the tab strip too: the frame is about this
// one setup, and the levels must own as much of the pixels as possible.
const P = new URLSearchParams(location.search);
const EMBED = P.get('embed') === '1';
const SHOT = P.get('shot') === '1';
const PICK = P.get('sym');
if (EMBED || SHOT) {
  const st = document.createElement('style');
  st.textContent = (EMBED ? '' : '') + (SHOT ? '#top{display:none!important}' : '')
    + '#legend{font-size:11.5px;padding:5px 8px}';
  document.head.appendChild(st);
}

const fmt = v => (v == null) ? '-' : (Math.abs(v) >= 1000
  ? v.toLocaleString('en-US', {maximumFractionDigits: 2})
  : String(+v.toFixed(v < 1 ? 5 : 4)));

function legend(sym) {
  const p = DATA[sym]; if (!p) { legEl.textContent = ''; return; }
  const up = p.side === 'long';
  const tp = p.tp || [];
  legEl.innerHTML = '<b>' + sym + '</b>' +
    '<span class="' + (up ? 't' : 's') + '">' + String(p.side || '').toUpperCase() + '</span>' +
    '<div class="kv"><i>E</i><span class="e">' + fmt(p.entry) + '</span></div>' +
    '<div class="kv"><i>SL</i><span class="s">' + fmt(p.be && p.sl_initial != null ? p.sl_initial : p.sl) + '</span></div>' +
    (p.be && p.sl_initial != null && Math.abs(p.sl_initial - p.sl) > 1e-12
      ? '<div class="kv"><i>BE</i><span>' + fmt(p.sl) + ' (TP1)</span></div>' : '') +
    tp.map((v, i) => v ? '<div class="kv"><i>TP' + (i + 1) + '</i><span class="t">' +
      fmt(v) + '</span></div>' : '').join('') +
    (p.rr ? '<div class="kv"><i>R:R</i><span>' + p.rr + '</span></div>' : '') +
    '<div class="kv"><i>risk $</i><span>' + fmt(p.risk) + '</span></div>' +
    (p.opened_wib ? '<div class="kv"><i>open</i><span>' + p.opened_wib + '</span></div>' : '');
}

function build(sym, el) {
  const p = DATA[sym];
  const chart = LightweightCharts.createChart(el, {
    layout: {background: {color: '#131722'}, textColor: '#d1d4dc',
             fontFamily: '-apple-system,BlinkMacSystemFont,Segoe UI,Roboto,sans-serif'},
    grid: {vertLines: {color: '#1f2430'}, horzLines: {color: '#1f2430'}},
    rightPriceScale: {borderColor: '#2a2e39', scaleMargins: {top: 0.12, bottom: 0.24}},
    timeScale: {borderColor: '#2a2e39', timeVisible: true, secondsVisible: false,
                rightOffset: 6},
    crosshair: {mode: LightweightCharts.CrosshairMode.Normal},
    width: el.clientWidth || 600, height: el.clientHeight || 400,
  });
  const candles = chart.addCandlestickSeries({
    upColor: '#089981', downColor: '#f23645',
    borderUpColor: '#089981', borderDownColor: '#f23645',
    wickUpColor: '#089981', wickDownColor: '#f23645',
  });
  candles.setData(p.rows.map(r => ({time: r[0], open: r[1], high: r[2],
                                    low: r[3], close: r[4]})));
  const vol = chart.addHistogramSeries({
    priceFormat: {type: 'volume'}, priceScaleId: '',
    priceLineVisible: false, lastValueVisible: false,
  });
  chart.priceScale('').applyOptions({scaleMargins: {top: 0.82, bottom: 0}});
  vol.setData(p.rows.map(r => ({time: r[0], value: r[5],
    color: r[4] >= r[1] ? 'rgba(8,153,129,.4)' : 'rgba(242,54,69,.4)'})));

  // The levels ARE the setup. createPriceLine draws them; applyOptions with a
  // priceLines array silently did nothing on this series (verified: 0 yellow
  // pixels on screen, and the levels only appeared after creating them one by
  // one -- so never trust the options object as proof they are visible).
  const add = (price, color, title, style, width) => {
    if (price == null || !isFinite(price)) return;
    candles.createPriceLine({price, color, lineWidth: width || 1,
      lineStyle: style == null ? 2 : style, axisLabelVisible: true, title});
  };
  // The SL line is the SETUP's stop, not the running stop. After TP1 the
  // ledger moves `sl` to breakeven (be_moved=true), so drawing `sl` alone would
  // archive a chart whose stop sits on the entry -- the geometry that produced
  // the trade would be lost. Draw the original stop and mark BE separately.
  const slLine = (p.be && p.sl_initial != null) ? p.sl_initial : p.sl;
  add(p.entry, LV.entry, 'ENTRY', 0, 2);
  add(slLine, LV.sl, p.be ? 'SL (awal)' : 'SL', 2, 1);
  if (p.be && p.sl_initial != null && Math.abs(slLine - p.sl) > 1e-12) {
    add(p.sl, '#9fb0cc', 'BE', 1, 1);
  }
  (p.tp || []).forEach((v, i) => add(v, LV.tp, 'TP' + (i + 1), 2, 1));

  if (p.opened_at) {
    candles.setMarkers([{time: nearest(p.rows, p.opened_at),
      position: p.side === 'long' ? 'belowBar' : 'aboveBar',
      color: LV.entry, shape: p.side === 'long' ? 'arrowUp' : 'arrowDown',
      text: String(p.side || '').toUpperCase() + ' ' + fmt(p.entry)}]);
  }
  chart.timeScale().fitContent();
  panes[sym] = {el, chart, candles};
  return panes[sym];
}

// A marker must sit on a candle time that exists, or Lightweight Charts throws.
function nearest(rows, ts) {
  if (!rows.length) return ts;
  let best = rows[0][0], d = Math.abs(rows[0][0] - ts);
  for (const r of rows) {
    const dd = Math.abs(r[0] - ts);
    if (dd < d) { d = dd; best = r[0]; }
  }
  return best;
}

function show(sym) {
  if (!DATA[sym]) return;
  cur = sym;
  Object.entries(panes).forEach(([s, p]) => p.el.classList.toggle('on', s === sym));
  // The pane must be visible BEFORE it is built: a hidden element measures 0x0,
  // and a chart created at 0x0 stays blank even after it is shown.
  if (!panes[sym]) {
    const el = document.createElement('div');
    el.className = 'pane on';
    wrapEl.appendChild(el);
    panes[sym] = {el, chart: null, candles: null};
    build(sym, el);
  } else {
    panes[sym].el.classList.add('on');
  }
  const p = panes[sym];
  p.chart.applyOptions({width: p.el.clientWidth, height: p.el.clientHeight});
  drawTabs(); legend(sym); persist();
}

function drawTabs() {
  tabsEl.textContent = '';
  ORDER.forEach(sym => {
    const p = DATA[sym];
    const b = document.createElement('div');
    b.className = 'tab' + (sym === cur ? ' active' : '');
    b.dataset.sym = sym;
    b.setAttribute('role', 'tab');
    const side = document.createElement('span');
    side.className = 'side ' + (p.side === 'long' ? 'long' : 'short');
    side.textContent = p.side === 'long' ? 'L' : 'S';
    const n = document.createElement('span');
    n.textContent = sym.replace('-USDT', '');
    b.append(side, n);
    b.onclick = () => show(sym);
    tabsEl.appendChild(b);
  });
  const a = tabsEl.querySelector('.tab.active');
  if (a && a.scrollIntoView) a.scrollIntoView({block: 'nearest', inline: 'nearest'});
}

function persist() {
  try { sessionStorage.setItem('clea_setup_tab', cur); } catch (e) {}
}

window.addEventListener('resize', () => {
  const p = panes[cur];
  if (p) p.chart.applyOptions({width: p.el.clientWidth, height: p.el.clientHeight});
});

(function init() {
  if (!ORDER.length) {
    document.getElementById('empty').hidden = false;
    document.getElementById('legend').hidden = true;
    return;
  }
  let want = PICK && DATA[String(PICK).toUpperCase()] ? String(PICK).toUpperCase() : null;
  if (!want) { try { want = sessionStorage.getItem('clea_setup_tab'); } catch (e) {} }
  show(want && DATA[want] ? want : ORDER[0]);
})();
</script></body></html>
"""


def render(out_path, lib_href=""):
    positions = load_positions()
    data, order, failed = {}, [], []
    for sym, p in sorted(positions.items()):
        try:
            rows = fetch(sym)
        except Exception:
            rows = []
        if len(rows) < 20:
            failed.append(sym)
            continue
        s = slim(p)
        s["rows"] = rows
        data[sym] = s
        order.append(sym)
    order.sort(key=lambda s: (data[s].get("opened_at") or 0), reverse=True)
    payload = json.dumps(data, separators=(",", ":"))
    # The library is inlined when it can be (self-contained page: the headless
    # screenshot needs no network, and the published file works on its own).
    lib = ""
    if lib_href and os.path.isfile(lib_href):
        with open(lib_href) as f:
            lib = f.read()
    page = (HTML.replace("__DATA__", payload)
                .replace("__ORDER__", json.dumps(order))
                .replace("__LIB__", lib))
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    with open(out_path, "w") as f:
        f.write(page)
    print(f"setup page: {out_path} ({len(order)} posisi"
          + (f", {len(failed)} gagal ambil kline: {','.join(failed)}" if failed else "")
          + ")")
    return 0 if order else 1


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=OUT)
    ap.add_argument("--lib", default=LIB,
                    help="path to lightweight-charts.js to inline into the page")
    a = ap.parse_args()
    return render(a.out, a.lib)


if __name__ == "__main__":
    sys.exit(main())
