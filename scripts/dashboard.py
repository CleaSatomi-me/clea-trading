#!/usr/bin/env python3
"""Render the paper-trade ledger into one self-contained HTML dashboard.

No server, no tunnel, no external assets: the output is a single file you can
open on a phone. Regenerated on every paper tick so it can never drift from
the ledger it claims to describe.

Usage: /usr/bin/python3 dashboard.py [out.html]
"""
import json
import os
import sys
import datetime

CACHE = os.path.expanduser("~/.hermes/cache/paper")
LEDGER = os.path.join(CACHE, "ledger.json")
FEED = "/home/hermes/.hermes/cache/charts/signals_latest.json"
OUT = sys.argv[1] if len(sys.argv) > 1 else os.path.join(CACHE, "dashboard.html")
WIB = datetime.timezone(datetime.timedelta(hours=7))
START = 10000.0


def load(path, default=None):
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return default


def fmt_usd(x):
    s = "{:,.2f}".format(x)
    return s.replace(",", "\x00").replace(".", ",").replace("\x00", ".")


def fmt_px(x):
    a = abs(x)
    if a >= 1000:
        d = 2
    elif a >= 100:
        d = 3
    elif a >= 1:
        d = 4
    elif a >= 0.01:
        d = 5
    else:
        d = 7
    return ("{:.%df}" % d).format(x)


def wib(ts):
    if not ts:
        return "-"
    return datetime.datetime.fromtimestamp(ts, WIB).strftime("%d/%m %H:%M")


def esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


def sparkline(values, w=560, h=90, pad=6):
    """Inline SVG polyline — no JS, no libraries."""
    if len(values) < 2:
        return ""
    lo, hi = min(values), max(values)
    if hi - lo < 1e-9:
        hi = lo + 1
    n = len(values)
    pts = []
    for i, v in enumerate(values):
        x = pad + i * (w - 2 * pad) / (n - 1)
        y = h - pad - (v - lo) * (h - 2 * pad) / (hi - lo)
        pts.append("%.1f,%.1f" % (x, y))
    up = values[-1] >= values[0]
    col = "#3ddc97" if up else "#ff6b6b"
    return (
        '<svg viewBox="0 0 %d %d" width="100%%" height="%d" preserveAspectRatio="none">'
        '<polyline points="%s" fill="none" stroke="%s" stroke-width="2.5" '
        'stroke-linejoin="round" stroke-linecap="round"/>'
        '</svg>' % (w, h, h, " ".join(pts), col)
    )


def main():
    d = load(LEDGER)
    if not d:
        sys.exit("ledger tidak terbaca: %s" % LEDGER)

    closed = d.get("closed", [])
    opens = d.get("open", [])
    equity = d.get("equity", START)
    realized = d.get("realized", 0.0)

    v2c = [p for p in closed if p.get("source") == "v2"]
    v2o = [p for p in opens if p.get("source") == "v2"]
    oldc = [p for p in closed if p.get("source") != "v2"]

    def stats(rows):
        if not rows:
            return dict(n=0, r=0.0, usd=0.0, win=0.0, avgw=0.0, avgl=0.0, pf=0.0)
        r = sum(p.get("pnl_r", 0) for p in rows)
        usd = sum(p.get("pnl_usd", 0) for p in rows)
        w = [p["pnl_r"] for p in rows if p.get("pnl_r", 0) > 0]
        l = [p["pnl_r"] for p in rows if p.get("pnl_r", 0) <= 0]
        gw = sum(w) if w else 0.0
        gl = abs(sum(l)) if l else 0.0
        return dict(n=len(rows), r=r, usd=usd,
                    win=(len(w) / len(rows) * 100) if rows else 0.0,
                    avgw=(sum(w) / len(w)) if w else 0.0,
                    avgl=(sum(l) / len(l)) if l else 0.0,
                    pf=(gw / gl) if gl else 0.0)

    S = stats(v2c)
    So = stats(oldc)

    # equity curve from closed trades, oldest first
    curve = [START]
    for p in sorted(closed, key=lambda x: x.get("closed_at", 0)):
        curve.append(curve[-1] + sum(m.get("net_usd", 0)
                                     for m in p.get("marks", [])))

    feed = load(FEED, {})
    fsig = feed.get("signals", [])
    fgen = feed.get("generated_wib", "-")

    ret = (equity / START - 1) * 100
    ret_col = "#3ddc97" if ret >= 0 else "#ff6b6b"

    # ---- open positions rows
    open_rows = []
    for p in opens:
        legs = p.get("marks", [])
        locked = sum(m.get("net_usd", 0) for m in legs)
        st = "Menunggu"
        if legs:
            st = "%d leg terealisasi" % len(legs)
        _s = esc(p.get("symbol", ""))
        open_rows.append(
            '<tr data-sym="%s"><td class="sym">%s</td><td class="%s">%s</td>'
            '<td>%s</td><td>%s</td><td>%s</td>'
            '<td class="live" data-f="last">-</td>'
            '<td class="live" data-f="r">-</td>'
            '<td>%s</td><td class="%s">%s</td><td>%s</td></tr>' % (
                _s, _s,
                "long" if p.get("side") == "long" else "short",
                "LONG" if p.get("side") == "long" else "SHORT",
                fmt_px(p.get("entry", 0)), fmt_px(p.get("sl", 0)),
                fmt_px(p.get("tp", [0])[0]), wib(p.get("opened_at")),
                "pos" if locked >= 0 else "neg",
                ("%+.2f" % locked) if legs else "-", esc(st)))

    # ---- closed rows (newest first)
    closed_rows = []
    for p in sorted(closed, key=lambda x: x.get("closed_at", 0), reverse=True)[:30]:
        r = p.get("pnl_r", 0)
        cls = "pos" if r > 0 else "neg"
        src = p.get("source") or "lama"
        closed_rows.append(
            '<tr><td class="sym">%s</td><td>%s</td><td class="%s">%s</td>'
            '<td>%s</td><td class="%s">%+.2fR</td><td class="%s">%s</td>'
            '<td class="dim">%s</td></tr>' % (
                esc(p.get("symbol", "")),
                "LONG" if p.get("side") == "long" else "SHORT",
                cls, esc(p.get("exit_reason", "")),
                fmt_px(p.get("entry", 0)), cls, r, cls,
                "%+.2f" % p.get("pnl_usd", 0), esc(src)))

    # ---- signal rows
    sig_rows = []
    for s in fsig[:12]:
        sig_rows.append(
            '<tr><td class="sym">%s</td><td class="%s">%s</td>'
            '<td>%s</td><td>%s</td><td>%s</td><td class="dim">%s</td></tr>' % (
                esc(s.get("sym", "")),
                "long" if s.get("side") == "LONG" else "short",
                esc(s.get("side", "")),
                fmt_px(s.get("entry_lo", 0)), fmt_px(s.get("sl", 0)),
                fmt_px((s.get("tp") or [0])[0]), esc(s.get("tp_basis", ""))))

    rej = feed.get("rejection", {})
    rej_txt = ", ".join("%s %d" % (k, v) for k, v in
                        sorted(rej.items(), key=lambda kv: -kv[1])) or "tidak ada"

    # ---- post-mortem of stopped-out trades
    pms = load(os.path.join(CACHE, "postmortem.json"), []) or []
    pm_rows, pm_counts = [], {}
    KIND_ID = {
        "sl_langsung_dilawan": "masuk lalu dibalas",
        "sl_bergerak_lalu_balik": "untung lalu balik",
        "sl_tidak_bergerak": "tidak bergerak",
        "sl_kena_sweep": "kena sapuan",
        "tp1_lalu_be": "TP1 lalu BE",
        "tidak_terbaca": "tidak terbaca",
    }
    for x in pms[:14]:
        k = x.get("kind", "")
        pm_counts[k] = pm_counts.get(k, 0) + 1
        r = x.get("pnl_r") or 0
        cls = "pos" if r > 0 else "neg"
        ev = x.get("ev") or {}
        pm_rows.append(
            '<tr><td class="dim">%s</td><td class="sym">%s</td><td>%s</td>'
            '<td class="%s">%+.2fR</td><td><b>%s</b></td>'
            '<td class="dim" style="font-size:11.5px">%s</td></tr>' % (
                esc(x.get("date", "")), esc(x.get("symbol", "").replace("-USDT", "")),
                esc((x.get("side") or "").upper()), cls, r,
                esc(KIND_ID.get(k, k)), esc(x.get("detail", ""))))
    pm_summary = " · ".join(
        "%s %d" % (KIND_ID.get(k, k), v)
        for k, v in sorted(pm_counts.items(), key=lambda kv: -kv[1]))

    # ---- findings panel
    finds = load(os.path.join(CACHE, "findings.json"), []) or []
    find_cards = []
    for f in finds[:8]:
        tag = f.get("tag", "")
        find_cards.append(
            '<div class="finding"><div class="fh"><span class="ftag">%s</span>'
            '<span class="fdate">%s</span></div>'
            '<div class="ftitle">%s</div><div class="fbody">%s</div></div>' % (
                esc(tag), esc(f.get("date", "")), esc(f.get("title", "")),
                esc(f.get("body", ""))))

    html = """<!DOCTYPE html>
<html lang="id"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Paper Trade — Clea</title>
<style>
:root{--bg:#0d1117;--card:#161b22;--line:#21262d;--tx:#e6edf3;--dim:#8b949e;
--pos:#3ddc97;--neg:#ff6b6b;--acc:#58a6ff}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--tx);
font:15px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif;
padding:16px;max-width:900px;margin:0 auto}
h1{font-size:19px;margin:0 0 2px;letter-spacing:-.2px}
.sub{color:var(--dim);font-size:12px;margin-bottom:16px}
.card{background:var(--card);border:1px solid var(--line);border-radius:12px;
padding:14px;margin-bottom:12px}
.big{font-size:30px;font-weight:700;letter-spacing:-1px;margin:2px 0}
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(120px,1fr));gap:10px}
.kv{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:10px}
.kv .k{color:var(--dim);font-size:11px;text-transform:uppercase;letter-spacing:.4px}
.kv .v{font-size:17px;font-weight:600;margin-top:2px}
table{width:100%%;border-collapse:collapse;font-size:13px}
th{text-align:left;color:var(--dim);font-weight:500;font-size:11px;
text-transform:uppercase;letter-spacing:.4px;padding:6px 6px;border-bottom:1px solid var(--line)}
td{padding:7px 6px;border-bottom:1px solid #1b2129}
tr:last-child td{border-bottom:0}
.sym{font-weight:600;white-space:nowrap}
.pos{color:var(--pos)}.neg{color:var(--neg)}
.long{color:var(--pos)}.short{color:var(--neg)}
.dim{color:var(--dim);font-size:12px}
h2{font-size:13px;text-transform:uppercase;letter-spacing:.6px;color:var(--dim);
margin:0 0 10px;font-weight:600}
.warn{background:#2d1b00;border-color:#5c3d00;color:#ffb454;font-size:12.5px}
.tag{display:inline-block;font-size:11px;padding:2px 8px;border-radius:20px;
border:1px solid var(--line);color:var(--dim);margin-right:6px}
.finding{border-left:2px solid var(--acc);padding:10px 0 10px 12px;margin-bottom:10px}
.finding:last-child{margin-bottom:0}
.fh{display:flex;align-items:center;gap:8px;margin-bottom:4px}
.ftag{font-size:10.5px;text-transform:uppercase;letter-spacing:.5px;
color:var(--acc);border:1px solid #1f4b7a;border-radius:4px;padding:1px 6px}
.fdate{font-size:11px;color:var(--dim)}
.ftitle{font-weight:600;font-size:14px;margin-bottom:3px}
.fbody{color:#b8c2cc;font-size:13px}
</style></head><body>

<h1>Paper Trade — Clea <a href="./chart.html" style="float:right;font-size:12px;font-weight:400;color:#2962ff;text-decoration:none;border:1px solid #2a2e39;border-radius:6px;padding:3px 9px">Chart realtime &rarr;</a></h1>
<div class="sub">Diperbarui %(now)s WIB · sumber: ledger v2 (sinyal scanner 1H)<br>Harga live: <span id="livestamp">memuat…</span> · auto-refresh 60 detik</div>

<div class="card">
  <div class="k dim" style="font-size:11px;text-transform:uppercase;letter-spacing:.5px">Equity</div>
  <div class="big">%(eq)s <span style="font-size:15px;color:%(rc)s">(%(ret)s%%)</span></div>
  <div class="dim" style="font-size:12px">Modal awal %(start)s USD · realized %(realized)s USD</div>
  %(spark)s
</div>

<div class="grid">
  <div class="kv"><div class="k">Trade v2</div><div class="v">%(n)d</div></div>
  <div class="kv"><div class="k">Total R</div><div class="v %(rc2)s">%(r)s</div></div>
  <div class="kv"><div class="k">Winrate</div><div class="v">%(win).0f%%</div></div>
  <div class="kv"><div class="k">Avg win</div><div class="v pos">%(aw)s</div></div>
  <div class="kv"><div class="k">Avg loss</div><div class="v neg">%(al)s</div></div>
  <div class="kv"><div class="k">Profit factor</div><div class="v">%(pf).2f</div></div>
  <div class="kv"><div class="k">Terbuka</div><div class="v">%(no)d</div></div>
  <div class="kv"><div class="k">Legacy closed</div><div class="v">%(nh)d</div></div>
</div>

<div class="card warn" style="margin-top:12px">
  <b>BELUM TERBUKTI.</b> Angka ini dari sinyal yang masih diuji, bukan
  rekomendasi. Trade v2 masih berkorelasi (satu scan = satu batch searah).
</div>

<div class="card">
  <h2>Temuan & hipotesis</h2>
  %(findcards)s
</div>

<div class="card">
  <h2>Evaluasi tiap SL — otomatis</h2>
  <div class="dim" style="font-size:11.5px;margin-bottom:8px">
    Ditulis oleh tick yang sama saat posisi ditutup. %(pmsum)s
  </div>
  <table>
    <tr><th>Tutup</th><th>Pair</th><th>Arah</th><th>Hasil</th><th>Sebab</th>
        <th>Bukti</th></tr>
    %(pmrows)s
  </table>
</div>

<div class="card">
  <h2>Posisi terbuka (%(no)d)</h2>
  <table>
    <tr><th>Simbol</th><th>Arah</th><th>Entry</th><th>SL</th><th>TP1</th>
        <th>Harga</th><th>R berjalan</th><th>Buka</th><th>Locked</th><th>Status</th></tr>
    %(openrows)s
  </table>
</div>

<div class="card">
  <h2>Trade tertutup terakhir</h2>
  <table>
    <tr><th>Simbol</th><th>Arah</th><th>Exit</th><th>Entry</th><th>R</th>
        <th>USD</th><th>Sumber</th></tr>
    %(closedrows)s
  </table>
</div>

<div class="card">
  <h2>Sinyal terakhir — %(fgen)s</h2>
  <div style="margin-bottom:10px">
    <span class="tag">%(nsig)d sinyal</span>
    <span class="tag">%(npairs)s pair terbaca</span>
  </div>
  <table>
    <tr><th>Pair</th><th>Arah</th><th>Entry</th><th>SL</th><th>TP1</th><th>TP basis</th></tr>
    %(sigrows)s
  </table>
  <div class="dim" style="margin-top:10px;font-size:11.5px">
    Gugur: %(rej)s
  </div>
</div>

<script>
// Live mark prices. prices.json is written on the same host by prices.py,
// so this is a same-origin read -- no CORS, no third-party proxy. BingX does
// not send Access-Control-Allow-Origin, so the browser cannot call it directly.
(function(){
  function fmt(v){
    if (v === null || v === undefined || isNaN(v)) return '-';
    var a = Math.abs(v);
    var d = a >= 1000 ? 2 : a >= 100 ? 3 : a >= 1 ? 4 : a >= 0.01 ? 5 : 8;
    return v.toFixed(d).replace('.', ',');
  }
  function paint(){
    fetch('./prices.json?t=' + Date.now(), {cache: 'no-store'})
      .then(function(r){ return r.ok ? r.json() : null; })
      .then(function(j){
        if (!j) return;
        var stamp = document.getElementById('livestamp');
        if (stamp) stamp.textContent = j.updated;
        var rows = document.querySelectorAll('tr[data-sym]');
        for (var i = 0; i < rows.length; i++) {
          var sym = rows[i].getAttribute('data-sym');
          var p = (j.prices || {})[sym];
          if (!p) continue;
          var cLast = rows[i].querySelector('[data-f="last"]');
          var cR = rows[i].querySelector('[data-f="r"]');
          if (cLast) cLast.textContent = fmt(p.last);
          if (cR) {
            cR.textContent = (p.r >= 0 ? '+' : '') + p.r.toFixed(2).replace('.', ',') + 'R';
            cR.className = 'live ' + (p.r >= 0 ? 'pos' : 'neg');
          }
        }
      })
      .catch(function(){});
  }
  paint();
  setInterval(paint, 60000);
})();
</script>
</body></html>
""" % dict(
        now=datetime.datetime.now(WIB).strftime("%d-%m-%Y %H:%M"),
        eq=fmt_usd(equity), rc=ret_col, ret="%+.2f" % ret,
        start=fmt_usd(START), realized=fmt_usd(realized),
        spark=sparkline(curve),
        n=S["n"], r="%+.2fR" % S["r"], rc2="pos" if S["r"] >= 0 else "neg",
        win=S["win"], aw="%+.2fR" % S["avgw"], al="%+.2fR" % S["avgl"],
        pf=S["pf"], no=len(opens), nh=So["n"],
        openrows="".join(open_rows) or '<tr><td colspan="10" class="dim">tidak ada</td></tr>',
        closedrows="".join(closed_rows) or '<tr><td colspan="7" class="dim">tidak ada</td></tr>',
        fgen=esc(fgen), nsig=len(fsig), npairs=feed.get("n_pairs", 0),
        sigrows="".join(sig_rows) or '<tr><td colspan="6" class="dim">tidak ada yang lolos</td></tr>',
        rej=esc(rej_txt),
        findcards="".join(find_cards) or '<div class="dim">belum ada temuan</div>',
        pmrows="".join(pm_rows) or '<tr><td colspan="6" class="dim">belum ada SL</td></tr>',
        pmsum=esc(pm_summary) or "-",
    )

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w") as f:
        f.write(html)
    print("saved: %s (%d bytes)" % (OUT, len(html)))


if __name__ == "__main__":
    main()
