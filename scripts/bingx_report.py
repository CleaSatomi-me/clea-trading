#!/usr/bin/env python3
"""Render the REAL BingX live-test record into one self-contained HTML report.

Reads the tick log (what was opened, at what price, with which stop) plus the
exchange income ledger (REALIZED_PNL / TRADING_FEE / FUNDING_FEE), so every
dollar in the report is the exchange's own number, not an estimate. Emits a
single page with inline SVG charts: equity curve, R per trade, waterfall of
gross -> fees -> funding -> floating.

Usage: python3 bingx_report.py [out.html]
Default out: ~/.hermes/cache/bingx_live_test/report.html
Published copy: ~/repos/clea-trading/docs/bingx.html (via sync_repo.sh).
Never prints or embeds API keys; no account ids, no order ids in the output.
"""
import json
import re
import sys
import time
import datetime
from pathlib import Path

sys.path.insert(0, str(Path.home() / ".hermes" / "scripts"))
BASE = Path.home() / ".hermes" / "cache/bingx_live_test"
LOG = BASE / "auto_run.log"
FIRST = BASE / "result_01.json"
OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else BASE / "report.html"
WIB = datetime.timezone(datetime.timedelta(hours=7))
START_EQUITY = 10.0


def ts_of(s):
    return time.mktime(time.strptime(s, "%d-%m-%Y %H:%M:%S")) - 7 * 3600


def esc(s):
    return str(s).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def usd(x, sign=False):
    s = "{:,.2f}".format(abs(x)).replace(",", "\x00").replace(".", ",").replace("\x00", ".")
    return ("-" if x < 0 else ("+" if sign and x > 0 else "")) + "$" + s


def r_fmt(x):
    return ("+" if x > 0 else "") + ("%.2f" % x).replace(".", ",") + "R"


def px(x):
    s = ("%.8f" % x).rstrip("0").rstrip(".")
    return s


# ---------------------------------------------------------------- trades from log
def parse_log():
    trades = []
    pend = {}
    if FIRST.exists():
        d = json.loads(FIRST.read_text())
        trades.append(dict(
            symbol=d["symbol"], side=d["side"], entry=d["entry_fill"], sl=0.11962,
            tp=d["exit_trigger"], qty=d["qty"], risk=d["planned_risk_usd"],
            fill_ts=ts_of("21-12-2026 00:02:47"), close_ts=ts_of("21-12-2026 08:03:55"),
            mode="uji manual", exit="Target TP", log_net=d["net_pnl_usd"], log_r=d["net_r"],
            log_fee=d["fee_entry_usd"] + d["fee_exit_usd"], log_fund=d["funding_usd"]))
    for line in LOG.read_text().splitlines():
        m = re.match(r"^(\d\d-\d\d-\d{4} \d\d:\d\d:\d\d) (.*)$", line)
        if not m:
            continue
        t = ts_of(m.group(1))
        b = m.group(2)
        g = re.match(r"LIMIT (\S+) ([\d.]+) @ ([\d.]+) SL ([\d.]+) TP ([\d.]+)", b)
        if g:
            base = g.group(1)
            pend[base] = dict(qty=float(g.group(2)), entry=float(g.group(3)),
                              sl=float(g.group(4)), tp=float(g.group(5)))
            continue
        g = re.match(r"FILLED (\S+) ([\d.]+) @ ([\d.]+)", b)
        if g:
            base = g.group(1).split("-")[0]
            p = pend.get(base) or {}
            side = "SHORT" if (p.get("sl") or 0) > float(g.group(3)) else "LONG"
            trades.append(dict(symbol=g.group(1), side=side, entry=float(g.group(3)),
                               sl=p.get("sl"), tp=p.get("tp"), qty=float(g.group(2)),
                               fill_ts=t, mode="limit scanner"))
            continue
        g = re.match(r"EMA-FILL (\S+) (LONG|SHORT) ([\d.]+) @ ([\d.]+) SL ([\d.]+) TP ([\d.]+)", b)
        if g:
            sym = g.group(1) if "-" in g.group(1) else g.group(1) + "-USDT"
            trades.append(dict(symbol=sym, side=g.group(2), entry=float(g.group(4)),
                               sl=float(g.group(5)), tp=float(g.group(6)),
                               qty=float(g.group(3)), fill_ts=t, mode="EMA cross"))
            continue
        g = re.match(r"(CLOSED|EOD-CLOSE) (\S+)", b)
        if g:
            sym = g.group(2)
            tr = next((x for x in reversed(trades) if x["symbol"] == sym and not x.get("close_ts")), None)
            if not tr:
                continue
            tr["close_ts"] = t
            tr["exit"] = "Tutup paksa 22:45" if g.group(1) == "EOD-CLOSE" else "Stop loss"
            continue
    return trades


# ---------------------------------------------------------------- income ledger
def build():
    import bingx_auto_exec as bx
    trades = parse_log()
    # The income endpoint only serves a rolling window (about a week) and is rate
    # limited (code 100410), so keep a local copy on disk: rows merge by tranId,
    # and the cache is only rewritten after a successful, non-empty response.
    cache_path = BASE / "income_cache.json"
    cache, stamp = [], 0.0
    try:
        blob = json.loads(cache_path.read_text())
        cache, stamp = blob.get("rows", []), float(blob.get("ts") or 0)
    except Exception:
        cache, stamp = [], 0.0
    if cache and time.time() - stamp < 600:
        rows = sorted(cache, key=lambda x: x["time"])
    else:
        fresh, ok = [], True
        for kind in ("REALIZED_PNL", "TRADING_FEE", "FUNDING_FEE"):
            r = bx.signed("/openApi/swap/v2/user/income",
                          {"incomeType": kind, "startTime": "0", "limit": "1000"})
            if r.get("code") != 0:
                ok = False
                break
            fresh += r.get("data") or []
        if ok and fresh:
            merged = {x.get("tranId") or (x["symbol"] + str(x["time"])): x for x in cache}
            for x in fresh:
                merged[x.get("tranId") or (x["symbol"] + str(x["time"]))] = x
            rows = sorted(merged.values(), key=lambda x: x["time"])
            try:
                cache_path.write_text(json.dumps({"ts": time.time(), "rows": rows}))
            except Exception:
                pass
        else:
            rows = sorted(cache, key=lambda x: x["time"])
    # Income rows are keyed by symbol. Every live trade so far used a fresh
    # symbol (the loop skips the last 8 symbols), so summing a symbol's rows is
    # exact and does not depend on tick timestamps (the 11:46 opening fee was
    # logged at the 11:51 tick, which is what a tight time window would miss).
    bysym = {}
    for x in rows:
        bysym.setdefault(x["symbol"], []).append(x)
    seen = set()
    for tr in trades:
        take = bysym.get(tr["symbol"], [])
        seen.add(tr["symbol"])
        if not take and tr.get("log_net") is not None:
            # The income endpoint keeps only a rolling window (XLM from 21-12 is
            # already gone), so fall back to the value captured on the test day.
            tr["net"] = tr["log_net"]
            tr["gross"] = tr.get("log_net", 0.0) - tr.get("log_fee", 0.0)
            tr["fees"] = tr.get("log_fee", 0.0)
            tr["fund"] = tr.get("log_fund", 0.0)
            tr["risk"] = tr["qty"] * abs(tr["entry"] - tr["sl"])
            tr["r"] = tr["net"] / tr["risk"] if tr["risk"] else 0.0
            tr["src"] = "log"
            continue
        tr["net"] = sum(float(x["income"]) for x in take)
        tr["risk"] = tr["qty"] * abs(tr["entry"] - tr["sl"])
        tr["r"] = tr["net"] / tr["risk"] if tr["risk"] else 0.0
        tr["gross"] = sum(float(x["income"]) for x in take if x["incomeType"] == "REALIZED_PNL")
        tr["fees"] = sum(float(x["income"]) for x in take if x["incomeType"] == "TRADING_FEE")
        tr["fund"] = sum(float(x["income"]) for x in take if x["incomeType"] == "FUNDING_FEE")
    rest = [x for x in rows if x["symbol"] not in seen]
    bal = (bx.signed("/openApi/swap/v2/user/balance").get("data") or {}).get("balance") or {}
    positions = bx.signed("/openApi/swap/v2/user/positions").get("data") or []
    opens = [p for p in positions if abs(float(p.get("positionAmt") or 0)) > 0]
    return trades, rows, rest, bal, opens, bx


# ---------------------------------------------------------------- svg pieces

def nice_ticks(lo, hi, n=5):
    import math
    span = hi - lo or 1.0
    raw = span / max(1, n - 1)
    mag = 10 ** math.floor(math.log10(raw))
    step = 10 * mag
    for mult in (1, 2, 2.5, 5):
        if raw <= mult * mag:
            step = mult * mag
            break
    v = math.floor(lo / step) * step
    out = []
    while v <= hi + step * 1e-9:
        out.append(round(v, 10))
        v += step
    return out


def svg_open(h, title=""):
    return ('<svg viewBox="0 0 760 %d" width="100%%" preserveAspectRatio="xMidYMid meet" '
            'role="img" aria-label="%s" style="display:block">' % (h, esc(title)))


def spark_line(pts, w=760, h=250, t0=0, t1=1):
    """Step/line equity chart. pts: [(ts, value)]"""
    l, r, t, b = 58, 20, 16, 30
    lo = min(v for _, v in pts)
    hi = max(v for _, v in pts)
    pad = (hi - lo) * 0.12 or 0.5
    lo -= pad
    hi += pad
    yt = nice_ticks(lo, hi)
    lo, hi = min(lo, yt[0]), max(hi, yt[-1])

    def X(ts):
        return l + (ts - t0) / max(1, t1 - t0) * (w - l - r)

    def Y(v):
        return t + (hi - v) / (hi - lo) * (h - t - b)

    s = [svg_open(h, "Kurva ekuitas")]
    s.append('<defs><linearGradient id="eg" x1="0" y1="0" x2="0" y2="1">'
             '<stop offset="0" stop-color="#37d5ff" stop-opacity="0.28"/>'
             '<stop offset="1" stop-color="#37d5ff" stop-opacity="0"/></linearGradient></defs>')
    # horizontal grid + y labels
    for v in yt:
        y = Y(v)
        s.append('<line x1="%d" y1="%.1f" x2="%d" y2="%.1f" stroke="rgba(255,255,255,.07)" stroke-width="1"/>'
                 % (l, y, w - r, y))
        s.append('<text x="%d" y="%.1f" fill="#8492a3" font-size="11" text-anchor="end">%s</text>'
                 % (l - 8, y + 4, usd(v)))
    # day ticks
    d0 = datetime.datetime.fromtimestamp(t0, WIB).replace(hour=0, minute=0, second=0, microsecond=0)
    cur = d0
    while cur.timestamp() <= t1:
        x = X(cur.timestamp())
        if l <= x <= w - r:
            s.append('<line x1="%.1f" y1="%d" x2="%.1f" y2="%d" stroke="rgba(255,255,255,.05)" stroke-width="1"/>'
                     % (x, t, x, h - b))
            s.append('<text x="%.1f" y="%d" fill="#8492a3" font-size="11" text-anchor="middle">%s</text>'
                     % (x, h - 10, cur.strftime("%d/%m")))
        cur += datetime.timedelta(days=1)
    # step path + area
    path = []
    for i, (ts, v) in enumerate(pts):
        x, y = X(ts), Y(v)
        if i == 0:
            path.append("M%.1f %.1f" % (x, y))
        else:
            path.append("H%.1f V%.1f" % (x, y))
    d = " ".join(path)
    s.append('<path d="%s L%.1f %.1f L%.1f %.1f Z" fill="url(#eg)" stroke="none"/>'
             % (d, X(pts[-1][0]), Y(lo), X(pts[0][0]), Y(lo)))
    s.append('<path d="%s" fill="none" stroke="#37d5ff" stroke-width="2.4" stroke-linejoin="round"/>' % d)
    for ts, v in pts[1:]:
        s.append('<circle cx="%.1f" cy="%.1f" r="3.2" fill="#0d121a" stroke="#37d5ff" stroke-width="2"/>'
                 % (X(ts), Y(v)))
    s.append("</svg>")
    return "".join(s)


def r_bars(trades, w=760, h=260):
    l, r, t, b = 70, 16, 26, 46
    n = len(trades)
    vals = [x["r"] for x in trades]
    yt = nice_ticks(min(min(vals) * 1.25, -0.5), max(max(vals) * 1.18, 0.5), 6)
    hi, lo = yt[-1], yt[0]

    def Y(v):
        return t + (hi - v) / (hi - lo) * (h - t - b)

    s = [svg_open(h, "R per trade")]
    step = (w - l - r) / n
    bw = min(58, step * 0.56)
    for v in yt:
        y = Y(v)
        zero = abs(v) < 1e-9
        s.append('<line x1="%d" y1="%.1f" x2="%d" y2="%.1f" stroke="%s" stroke-width="%s"/>'
                 % (l, y, w - r, y, "rgba(255,255,255,.22)" if zero else "rgba(255,255,255,.07)",
                    1.2 if zero else 1))
        s.append('<text x="%d" y="%.1f" fill="#8492a3" font-size="11" text-anchor="end">%s</text>'
                 % (l - 8, y + 4, r_fmt(v)))
    for i, tr in enumerate(trades):
        cx = l + step * (i + 0.5)
        v = tr["r"]
        y0, y1 = Y(0), Y(v)
        col = "#2ee6a1" if v > 0.10 else ("#ff5f6d" if v < -0.10 else "#ffb454")
        s.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" rx="5" fill="%s" opacity="0.88"/>'
                 % (cx - bw / 2, min(y0, y1), bw, max(2.5, abs(y1 - y0)), col))
        ty = min(y0, y1) - 7 if v >= 0 else max(y0, y1) + 15
        s.append('<text x="%.1f" y="%.1f" fill="%s" font-size="12" font-weight="700" text-anchor="middle">%s</text>'
                 % (cx, ty, col, r_fmt(v)))
        base = tr["symbol"].split("-")[0]
        s.append('<text x="%.1f" y="%d" fill="#e9f0f8" font-size="12" font-weight="650" text-anchor="middle">%s</text>'
                 % (cx, h - b + 16, esc(base)))
        s.append('<text x="%.1f" y="%d" fill="#6b7888" font-size="9.5" text-anchor="middle">%s</text>'
                 % (cx, h - b + 29, esc(tr["mode"])))
    s.append("</svg>")
    return "".join(s)


def waterfall(items, w=760, h=250):
    """items: [(label, delta, kind)] where kind in start/step/total."""
    l, r, t, b = 56, 16, 26, 44
    run = 0.0
    bars = []
    lo = hi = 0.0
    for label, v, kind in items:
        if kind == "total":
            bars.append((label, 0.0, v, v, "total"))
            lo, hi = min(lo, v), max(hi, 0.0)
        else:
            a, z = run, run + v
            bars.append((label, a, z, v, kind))
            lo, hi = min(lo, a, z), max(hi, a, z)
            run = z
    pad = max((hi - lo) * 0.18, 0.02)
    lo -= pad
    hi += pad
    yt = nice_ticks(lo, hi, 5)
    lo, hi = min(lo, yt[0]), max(hi, yt[-1])

    def Y(v):
        return t + (hi - v) / (hi - lo) * (h - t - b)

    s = [svg_open(h, "Air terjun: kotor, fee, funding, terapung")]
    n = len(bars)
    step = (w - l - r) / n
    bw = min(92, step * 0.56)
    # grid
    for v in yt:
        y = Y(v)
        s.append('<line x1="%d" y1="%.1f" x2="%d" y2="%.1f" stroke="rgba(255,255,255,.07)" stroke-width="1"/>'
                 % (l, y, w - r, y))
        s.append('<text x="%d" y="%.1f" fill="#8492a3" font-size="10.5" text-anchor="end">%s</text>'
                 % (l - 8, y + 4, usd(v, sign=True)))
    for i, (label, a, z, v, kind) in enumerate(bars):
        cx = l + step * (i + 0.5)
        if kind == "total":
            col = "#37d5ff"
        elif v >= 0:
            col = "#2ee6a1"
        else:
            col = "#ff5f6d"
        ya, yz = Y(a), Y(z)
        s.append('<rect x="%.1f" y="%.1f" width="%.1f" height="%.1f" rx="5" fill="%s" opacity="%s"/>'
                 % (cx - bw / 2, min(ya, yz), bw, max(2.5, abs(yz - ya)), col,
                     "0.92" if kind == "total" else "0.8"))
        ty = min(ya, yz) - 8 if v <= 0 else max(ya, yz) + 16
        s.append('<text x="%.1f" y="%.1f" fill="%s" font-size="12" font-weight="700" text-anchor="middle">%s</text>'
                 % (cx, ty, col, usd(v, sign=True)))
        s.append('<text x="%.1f" y="%d" fill="#e9f0f8" font-size="11.5" text-anchor="middle">%s</text>'
                 % (cx, h - b + 16, esc(label)))
    s.append("</svg>")
    return "".join(s)


CSS = """
:root{--bg:#06090e;--panel:rgba(20,26,36,.72);--line:rgba(255,255,255,.075);
--tx:#e9f0f8;--dim:#8492a3;--dim2:#6b7888;--pos:#2ee6a1;--neg:#ff5f6d;--acc:#37d5ff;
--violet:#a75cff;--gold:#ffb454}
*{box-sizing:border-box}
body{margin:0;color:var(--tx);padding:18px 16px 60px;
padding-left:clamp(14px,3vw,44px);padding-right:clamp(14px,3vw,44px);
font:15px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",Inter,Roboto,sans-serif;
background:radial-gradient(880px 460px at 8% -12%,rgba(55,213,255,.13),transparent 62%),
radial-gradient(760px 420px at 96% -6%,rgba(167,92,255,.15),transparent 60%),
radial-gradient(600px 300px at 50% 108%,rgba(46,230,161,.07),transparent 65%),var(--bg);
background-attachment:fixed;-webkit-font-smoothing:antialiased}
a{color:var(--acc);text-decoration:none}
.hero{position:relative;border-radius:18px;padding:18px;margin-bottom:14px;
background:linear-gradient(160deg,rgba(28,36,50,.92),rgba(13,18,26,.9));
border:1px solid var(--line);box-shadow:0 18px 44px -22px rgba(0,0,0,.9)}
.hrow{display:flex;justify-content:space-between;align-items:flex-start;gap:12px;flex-wrap:wrap}
.brand{display:flex;align-items:center;gap:10px}
.dot{width:9px;height:9px;border-radius:50%;background:var(--pos);box-shadow:0 0 0 4px rgba(46,230,161,.18)}
h1{font-size:17px;margin:0;letter-spacing:-.2px;font-weight:650}
.tagline{color:var(--dim);font-size:11.5px}
.btn{font-size:12px;font-weight:600;padding:7px 13px;border-radius:9px;
border:1px solid rgba(55,213,255,.4);color:#dff7ff;white-space:nowrap;
background:linear-gradient(120deg,rgba(55,213,255,.18),rgba(167,92,255,.18))}
.eqlabel{color:var(--dim);font-size:10.5px;text-transform:uppercase;letter-spacing:1.1px;margin-top:14px}
.eq{display:flex;align-items:baseline;gap:10px;flex-wrap:wrap;margin-top:1px}
.eqnum{font-size:38px;font-weight:750;letter-spacing:-1.6px;line-height:1.05;
background:linear-gradient(100deg,#fff 20%,#9fe9ff 60%,#c9a7ff 100%);
-webkit-background-clip:text;background-clip:text;color:transparent}
.chipret{font-size:14px;font-weight:700;padding:3px 10px;border-radius:20px;
border:1px solid currentColor;background:rgba(255,255,255,.04)}
.split{display:flex;flex-wrap:wrap;gap:7px;margin-top:10px}
.spt{white-space:nowrap;font-size:11.5px;color:var(--dim);background:rgba(255,255,255,.045);
border:1px solid var(--line);border-radius:7px;padding:3px 9px}
.spt b{font-weight:700;margin-left:2px}
.banner{font-size:12px;color:#9fb1c4;letter-spacing:.4px;margin-bottom:6px}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:10px;margin-bottom:14px}
.kv{background:var(--panel);border:1px solid var(--line);border-radius:12px;padding:11px 13px}
.kv .k{color:var(--dim);font-size:10.5px;text-transform:uppercase;letter-spacing:.9px}
.kv .v{font-size:20px;font-weight:700;margin-top:2px}
.card{background:var(--panel);border:1px solid var(--line);border-radius:16px;padding:14px 16px;margin-bottom:14px}
.card h2{font-size:13.5px;margin:0 0 2px;font-weight:650;letter-spacing:-.1px}
.card .sub{color:var(--dim);font-size:11.5px;margin-bottom:10px}
table{width:100%;border-collapse:collapse;font-size:12.5px}
th{text-align:left;color:var(--dim);font-weight:600;font-size:10.5px;text-transform:uppercase;
letter-spacing:.7px;padding:6px 8px;border-bottom:1px solid var(--line);white-space:nowrap}
td{padding:7px 8px;border-bottom:1px solid rgba(255,255,255,.05);white-space:nowrap;
font-variant-numeric:tabular-nums}
.up{color:var(--pos)}.down{color:var(--neg)}.flat{color:var(--gold)}
.note{color:var(--dim);font-size:11.5px;line-height:1.6}
.note b{color:#c7d3e1;font-weight:600}
.foot{color:var(--dim2);font-size:11px;margin-top:18px}
@media(max-width:560px){td,th{padding:6px 5px;font-size:11.5px}}
"""


TEMPLATE = """<!DOCTYPE html><html lang="id"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>BingX Real — Clea</title><style>@@CSS@@</style></head><body>
<div class="hero">
 <div class="hrow"><div class="brand"><span class="dot"></span><div>
 <div class="banner">━━━ 💵 REAL ASSET · BINGX ━━━</div>
 <h1>Uji live perps — Clea</h1>
 <div class="tagline">Akun kecil $10 · leverage 10x · risiko 1%/posisi · SL/TP nempel di bursa</div>
 </div></div>
 <a class="btn" href="./index.html">← Dashboard utama</a></div>
 <div class="eqlabel">Ekuitas</div>
 <div class="eq"><span class="eqnum">@@EQ@@</span>
 <span class="chipret" style="color:@@RETCOL@@">@@RET@@</span></div>
 <div class="tagline" style="margin-top:6px">dari modal $10,00 · net terealisasi @@NET@@ · posisi terbuka @@NOPEN@@</div>
 <div class="split" style="margin-top:9px">@@MODES@@</div>
</div>

<div class="grid">
 <div class="kv"><div class="k">Trade tutup</div><div class="v">@@NCLOSE@@</div></div>
 <div class="kv"><div class="k">Menang</div><div class="v up">@@WINS@@</div></div>
 <div class="kv"><div class="k">Kalah</div><div class="v down">@@LOSSES@@</div></div>
 <div class="kv"><div class="k">Datar</div><div class="v flat">@@FLATS@@</div></div>
 <div class="kv"><div class="k">Total R</div><div class="v @@RCLS@@">@@RSUM@@</div></div>
 <div class="kv"><div class="k">Rata-rata R</div><div class="v @@RCLS@@">@@RAVG@@</div></div>
 <div class="kv"><div class="k">Net terealisasi</div><div class="v @@NCLS@@">@@NET@@</div></div>
</div>

<div class="card">
 <h2>Kurva ekuitas</h2>
 <div class="sub">Tiap undakan = satu trade tutup (net setelah fee + funding), dimulai dari $10,00.</div>
 @@EQS@@
</div>

<div class="card">
 <h2>Hasil per trade (R)</h2>
 <div class="sub">R = net (API) ÷ risiko rencana (qty × |entry − SL|). Hijau menang, merah kalah, kuning datar.</div>
 @@RS@@
</div>

<div class="card">
 <h2>Dari kotor ke ekuitas</h2>
 <div class="sub">PnL kotor − fee + funding + terapung = perubahan ekuitas.</div>
 @@WFS@@
</div>

<div class="card">
 <h2>Daftar trade</h2>
 <div class="sub">Sumber angka: income ledger API BingX (REALIZED_PNL + TRADING_FEE + FUNDING_FEE).</div>
 <div style="overflow-x:auto"><table><thead><tr>
 <th>Tutup</th><th>Simbol</th><th>Arah</th><th>Mode</th><th>Entry</th><th>SL</th><th>Qty</th>
 <th>Risiko</th><th>Net</th><th>R</th><th>Keluar</th></tr></thead>
 <tbody>@@ROWS@@</tbody></table></div>
</div>

<div class="card">
 <h2>Posisi terbuka</h2>
 <div class="sub">Floating dari API; SL/TP dari state loop (terpasang di bursa).</div>
 <div style="overflow-x:auto"><table><thead><tr>
 <th>Simbol</th><th>Arah</th><th>Mode</th><th>Entry</th><th>Mark</th><th>Qty</th><th>Notional</th>
 <th>Floating</th><th>SL</th><th>TP</th><th>Sumber</th></tr></thead>
 <tbody>@@OPENROWS@@</tbody></table></div>
</div>

<div class="card">
 <h2>Catatan</h2>
 <p class="note">
 <b>Net</b> = jumlah REALIZED_PNL + TRADING_FEE + FUNDING_FEE per trade dari API BingX. Angka R di sini bisa beda
 tipis dari log tick (log menghitung mulai dari <i>opened_ts</i>, sehingga sebagian fee entry terlewat — mis. AAVE
 tercatat −1,17R di log vs <b>−1,27R</b> di sini).<br>
 <b>Trade XLM</b> = uji manual pertama (limit maker 0,02%, TP exchange-side, <b>+2,14R</b>).<br>
 <b>AAVE &amp; DRV</b> = dari mode EMA-cross 15m yang dinyalakan 25-12 atas backtest yang ternyata bocor
 (look-ahead). Mode itu sudah <b>dimatikan 26-12 15:41</b>; backtest bebas look-ahead: rata-rata −0,22 s/d −0,37R/trade.<br>
 <b>JST</b> masih terbuka, dikelola aturan exit normal (stop pindah BE di +1R, trail 0,2R dari puncak, flatten 22:45 WIB).<br>
 <b>Aturan aktif</b>: maks 3 posisi terpicu/hari, maks 3 terbuka, risiko ≤1% ekuitas, leverage 10x, notional ≤300%
 ekuitas, gate volatil 2,5× median, filter tren BTC 1H, jam tenang 23:00–07:00, flatten 22:45, halt di ekuitas &lt;$8.
 </p>
</div>

<div class="foot">Diperbarui @@UPDATED@@ · sumber: auto_run.log + API BingX · halaman statis, tanpa kunci API di dalamnya.</div>
</body></html>"""


def main():
    trades, rows, rest, bal, opens, bx = build()
    closed = [t for t in trades if t.get("close_ts")]
    closed.sort(key=lambda x: x["close_ts"])
    equity = float(bal.get("equity") or 0)
    unreal = float(bal.get("unrealizedProfit") or 0)
    now = time.time()

    net_closed = sum(t["net"] for t in closed)
    r_sum = sum(t["r"] for t in closed)
    wins = sum(1 for t in closed if t["r"] > 0.10)
    losses = sum(1 for t in closed if t["r"] < -0.10)
    flats = len(closed) - wins - losses
    fallback = [t for t in trades if t.get("src") == "log"]
    gross = sum(float(x["income"]) for x in rows if x["incomeType"] == "REALIZED_PNL") + sum(t["gross"] for t in fallback)
    fees = sum(float(x["income"]) for x in rows if x["incomeType"] == "TRADING_FEE") + sum(t["fees"] for t in fallback)
    fund = sum(float(x["income"]) for x in rows if x["incomeType"] == "FUNDING_FEE") + sum(t["fund"] for t in fallback)
    retard = (equity / START_EQUITY - 1) * 100
    retcls = "var(--pos)" if retard >= 0 else "var(--neg)"
    rettxt = ("%+.2f" % retard).replace(".", ",") + "%"

    # equity curve: start at first fill with START_EQUITY, step after each close
    pts = [(min(t["fill_ts"] for t in closed), START_EQUITY)]
    eq = START_EQUITY
    for t in closed:
        eq += t["net"]
        pts.append((t["close_ts"], eq))
    if rest:
        pts.append((max(t["fill_ts"] for t in trades),
                    eq + sum(float(x["income"]) for x in rest)))
    pts.append((now, equity))

    t0 = pts[0][0] - 3600
    t1 = now + 1800

    # waterfall: gross -> fees -> funding -> floating -> equity change
    wf_items = [("PnL kotor", gross, "step"), ("Fee", fees, "step"),
                ("Funding", fund, "step"), ("Terapung", unreal, "step"),
                ("Ekuitas", equity - START_EQUITY, "total")]

    def tr_row(t):
        cls = "up" if t["r"] > 0.10 else ("down" if t["r"] < -0.10 else "flat")
        dt = datetime.datetime.fromtimestamp(t["close_ts"], WIB).strftime("%d/%m %H:%M")
        return ("<tr><td>" + dt + "</td><td><b>" + esc(t["symbol"].split("-")[0]) + "</b></td>"
                "<td>" + t["side"] + "</td><td>" + esc(t["mode"]) + "</td><td>" + px(t["entry"])
                + "</td><td>" + px(t["sl"]) + "</td><td>" + ("%g" % t["qty"])
                + "</td><td>" + usd(t["risk"]) + "</td><td class='" + cls + "'>" + usd(t["net"], True)
                + "</td><td class='" + cls + "'><b>" + r_fmt(t["r"]) + "</b></td><td>"
                + esc(t["exit"]) + "</td></tr>")
    tr_rows = "".join(tr_row(t) for t in closed)
    mode_parts = []
    for mode in ("uji manual", "limit scanner", "EMA cross"):
        mt = [t for t in closed if t["mode"] == mode]
        if not mt:
            continue
        mn = sum(t["net"] for t in mt)
        mr = sum(t["r"] for t in mt)
        mcls = "up" if mn > 0 else ("down" if mn < 0 else "flat")
        mode_parts.append("<span class='spt'>" + esc(mode) + " <b>" + str(len(mt)) + " trade</b> &middot; <b class='"
                          + mcls + "'>" + usd(mn, True) + " (" + r_fmt(mr) + ")</b></span>")
    mode_html = " ".join(mode_parts)
    open_rows = ""
    try:
        stt = json.loads((BASE / "auto_state.json").read_text())
        tracked = {o["symbol"]: o for o in (stt.get("opens") or [])}
    except Exception:
        tracked = {}
    for p in opens:
        sym = p["symbol"]
        side = p.get("positionSide") or "LONG"
        up = float(p.get("unrealizedProfit") or 0)
        entry = float(p.get("avgPrice") or 0)
        mark = float(p.get("markPrice") or 0)
        qty = abs(float(p.get("positionAmt") or 0))
        tr = tracked.get(sym, {})
        flo = "up" if up >= 0 else "down"
        open_rows += ("<tr><td><b>" + esc(sym.split("-")[0]) + "</b></td><td>" + side + "</td>"
                      "<td>EMA cross</td><td>" + px(entry) + "</td><td>" + px(mark) + "</td><td>"
                      + ("%g" % qty) + "</td><td>~$" + ("%.2f" % (qty * mark)) + "</td><td class='"
                      + flo + "'>" + usd(up, True) + "</td><td>" + px(tr.get("sl", 0))
                      + "</td><td>" + px(tr.get("tp", 0)) + "</td><td>" + esc("EMA cross" if tr.get("mode") == "ema" else tr.get("mode", ""))
                      + "</td></tr>")
    updated = datetime.datetime.now(WIB).strftime("%d-%m-%Y %H:%M WIB")
    html = TEMPLATE
    reps = {
        "@@CSS@@": CSS,
        "@@EQ@@": usd(equity),
        "@@RETCOL@@": retcls,
        "@@RET@@": rettxt,
        "@@NET@@": usd(net_closed, True),
        "@@NOPEN@@": str(len(opens)),
        "@@NCLOSE@@": str(len(closed)),
        "@@WINS@@": str(wins),
        "@@LOSSES@@": str(losses),
        "@@FLATS@@": str(flats),
        "@@RCLS@@": "up" if r_sum > 0 else ("down" if r_sum < 0 else "flat"),
        "@@RSUM@@": r_fmt(r_sum),
        "@@RAVG@@": r_fmt(r_sum / len(closed)) if closed else "0R",
        "@@NCLS@@": "up" if net_closed > 0 else "down",
        "@@EQS@@": spark_line(pts, t0=t0, t1=t1),
        "@@RS@@": r_bars(closed),
        "@@WFS@@": waterfall(wf_items),
        "@@ROWS@@": tr_rows,
        "@@OPENROWS@@": open_rows,
        "@@UPDATED@@": updated,
        "@@UNREAL@@": usd(unreal, True),
        "@@MODES@@": mode_html,
    }
    for k, v in reps.items():
        html = html.replace(k, str(v))
    left = [k for k in reps if k in html]
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(html)
    print("wrote", OUT, len(html), "bytes;", len(closed), "closed,", len(opens), "open",
          ("LEFTOVER " + ",".join(left)) if left else "")


if __name__ == "__main__":
    main()
