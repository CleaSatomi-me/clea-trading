#!/usr/bin/env python3
"""Hourly paper-trade tick for cron.

Settles open positions, scans for new setups, opens them, and prints a SHORT
report. Empty stdout = nothing happened = cron stays silent.
"""
import os, sys, time, subprocess
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import paper_trade as pt
import quiet_hours

PAIRS = ["BTC-USDT", "ETH-USDT", "SOL-USDT", "BNB-USDT", "XRP-USDT", "DOGE-USDT",
         "ADA-USDT", "AVAX-USDT", "LINK-USDT", "LTC-USDT", "DOT-USDT", "TRX-USDT",
         "NEAR-USDT", "APT-USDT", "ARB-USDT", "OP-USDT", "SUI-USDT", "TIA-USDT",
         "POL-USDT", "FIL-USDT", "AAVE-USDT", "UNI-USDT", "ATOM-USDT", "INJ-USDT",
         "SEI-USDT", "ICP-USDT", "ETC-USDT", "1000PEPE-USDT", "WIF-USDT", "MNT-USDT"]

# tps are multiples of risk, so RR(TP1) is always 1.0 — gate on stop width.
MIN_STOP_ATR = 2.5
MAX_STOP_ATR = 4.0
# prices.json is refreshed every 5 min by the "Harga live posisi terbuka" cron.
# Beyond this age the footer falls back to the stored ledger value rather than
# quoting a live equity built from dead prices.
STALE_MIN = 15.0
lines = []

d = pt.load()
before_closed = len(d["closed"])

# 1. settle what is already open
try:
    pt.settle(d)
    pt.save(d)
except Exception as e:
    lines.append(f"⚠️ settle error: {e}")

# 2. report closures since last tick
if before_closed:
    new_closed = d["closed"][before_closed:]
else:
    new_closed = list(d["closed"])
for p in new_closed:
    emoji = "✅" if p.get("pnl_usd", 0) > 0 else "❌"
    lines.append(
        f"{emoji} {p['symbol']} {p['side'].upper()} {p['exit_reason']} "
        f"{pt.fmt(p['pnl_usd'])} USD ({p.get('pnl_r'):+.2f}R)"
    )

# 3. open from the SAME feed the hourly report is built from, so the ledger
#    measures exactly what gets published. The old path re-scanned with its own
#    rules (stop 2.5-4.0 ATR, RR always 1.0) and would have rejected 100% of the
#    v2 geometry (median stop 0.57 ATR) -- a scoreboard for a strategy nobody sees.
#
#    Quiet hours (23:00-07:00 WIB) block NEW positions only. Settling above
#    still ran, so anything already open can hit its stop or target overnight;
#    freezing that would park risk unwatched for eight hours, which is the
#    opposite of what a pause is for.
_quiet = quiet_hours.is_blackout()
if _quiet:
    opened, feed_err, skipped = [], None, []
else:
    opened, feed_err, skipped = pt.open_from_feed(d, max_open=6)

# v3 runs as a SHADOW book: same engine, same settlement, different geometry.
# Separate `source` tag means the two versions can be compared trade-for-trade
# instead of being averaged into one number that describes neither.
try:
    if _quiet:
        _o3, _e3, _s3 = [], None, []
    else:
        _o3, _e3, _s3 = pt.open_from_feed(d, max_open=6,
                                     feed_path=os.path.expanduser(
                                         "~/.hermes/cache/charts/signals_v3.json"),
                                     version="v3")
    if _o3:
        lines.append("🧪 v3 shadow: %d posisi dibuka" % len(_o3))
    if _s3:
        lines.append("🧪 v3 dilewati: %s" % "; ".join(_s3[:3]))
except Exception as e:
    lines.append("⚠️ v3: %s" % e)
if feed_err:
    lines.append(f"⚠️ feed: {feed_err}")
if skipped:
    lines.append(f"⏭️ dilewati: {'; '.join(skipped[:3])}")

if opened:
    pt.save(d)
    for pos in opened:
        atr = pos.get("atr_ref") or 0.0
        risk = abs(pos["sl"] - pos["entry"])
        stop_atr = (risk / atr) if atr else 0.0
        lines.append(
            f"🆕 {pos['symbol']} {pos['side'].upper()} @ {pt.fmt_price(pos['entry'])} · "
            f"SL {pt.fmt_price(pos['sl'])} · TP1 {pt.fmt_price(pos['tp'][0])} · "
            f"stop {stop_atr:.2f} ATR"
        )

    # Archive the setup for every position just opened: "tiap aku atau kamu
    # trading, setup-nya ikut disimpan". Fire-and-forget on purpose -- a
    # screenshot takes ~6s per symbol and must never delay the tick or the
    # settlement that follows; archive_new.py rebuilds the page itself and
    # ignores symbols with no open position.
    try:
        # v3 legs share the symbol with their v2 twin, so a plain union keeps one
        # capture per pair instead of rewriting the same picture twice.
        _syms = list(dict.fromkeys(
            [p["symbol"] for p in opened] + [p["symbol"] for p in (_o3 or [])]))
        _log = open(os.path.expanduser("~/.hermes/cache/setups/archive_new.out"), "a")
        _log.write(f"\n--- {time.strftime('%Y-%m-%d %H:%M:%S')} tick: {len(_syms)} new\n")
        _log.flush()
        subprocess.Popen(
            ["/usr/bin/python3", os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                              "archive_new.py")] + _syms,
            stdout=_log, stderr=subprocess.STDOUT,
            start_new_session=True, cwd=os.path.dirname(os.path.abspath(__file__)),
        )
    except Exception as _e:
        lines.append(f"⚠️ arsip setup: {_e}")

# 4b. post-mortem every stop that just closed -- the user asked for this to be
#     automatic, not a manual note: "setiap entri yang terkena stop loss kamu
#     langsung evaluasi". Appends to findings.json, which the dashboard renders.
try:
    import postmortem
    for _pm in postmortem.run(d):
        if _pm["kind"] != "tp1_lalu_be":
            lines.append("🔍 %s %s — %s (%.2fR)" % (
                _pm["symbol"], _pm["side"].upper(), _pm["headline"],
                _pm["pnl_r"] or 0))
except Exception as e:
    lines.append(f"⚠️ postmortem: {e}")

# 4. one-line equity footer, only when something happened.
#
# `d["equity"]` is the ledger's stored value: start + realized + marks already
# banked from partial exits, WITHOUT unrealized P/L on legs still running. It is
# only recomputed by the hourly dashboard build, so it lags by up to an hour and
# understates equity whenever open positions are in profit. On 11 Des the footer
# said 16.723,61 while the live figure was ~20.7-24.3K — three different numbers
# on the same screen (dashboard live, stored ledger, this notification).
#
# Prefer prices.json (refreshed every 5 min) and fall back to the ledger when it
# is missing or stale beyond STALE_MIN, so the footer never quotes dead data.
if lines:
    eq = d["equity"]
    src = "ledger"
    try:
        import json as _json, datetime as _dt
        _pf = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..",
                           "cache", "paper", "prices.json")
        with open(_pf) as _fh:
            _pr = _json.load(_fh)
        _stamp = _dt.datetime.strptime(_pr.get("updated", ""), "%d-%m-%Y %H:%M:%S")
        # `updated` is written in WIB (UTC+7) by prices.py, but the host clock is
        # UTC. Comparing them raw yields a NEGATIVE age (-419 min on 11 Des),
        # which sails through a `<= STALE_MIN` check and quotes dead data as live.
        # Normalise both sides to naive-WIB before subtracting.
        _now_wib = _dt.datetime.now(_dt.timezone.utc).replace(tzinfo=None) \
            + _dt.timedelta(hours=7)
        _age_min = (_now_wib - _stamp).total_seconds() / 60.0
        if (_age_min <= STALE_MIN and _pr.get("eq_realized") is not None
                and _pr.get("usd_open_total") is not None):
            eq = (_pr.get("eq_start") or 10000.0) + _pr["eq_realized"] \
                + (_pr.get("usd_open_base") or 0.0) + _pr["usd_open_total"]
            src = "live"
    except Exception:
        pass
    tot = (eq / d["equity_start"] - 1) * 100
    extra = f" · open {len(d['open'])}" if d["open"] else ""
    # pt.fmt() already returns Indonesian style ("16.723,61"). The old blanket
    # `.replace(".", ",")` — meant to convert only the percent's decimal point —
    # also rewrote the thousands separator, printing "16,723,61". Format the
    # percent explicitly and leave fmt()'s output alone.
    pct = f"{tot:+.2f}".replace(".", ",")
    lines.append("💰 " + pt.fmt(eq) + " USD (" + pct + "%" + extra + ")")
    # Divider so the reader can tell this feed apart from the real-asset one at a glance.
    lines.insert(0, "━━━ 📄 PAPER TRADE · SIMULASI ━━━")
    _ex = (_dt.datetime.now(_dt.timezone.utc) + _dt.timedelta(hours=7)).strftime("%d-%m-%Y %H:%M:%S")
    lines.insert(1, "\U0001F550 dieksekusi " + _ex + " WIB")
    print("\n".join(lines))

# 5. refresh the single xlsx ledger (overwrite, never accumulate files)
import subprocess
_xlsx = os.path.expanduser("~/.hermes/scripts/export_xlsx.py")
if os.path.exists(_xlsx):
    try:
        subprocess.run(["/usr/bin/python3", _xlsx],
                       capture_output=True, timeout=180, check=False)
    except Exception:
        pass

# 6. regenerate the HTML dashboard from the same ledger (single source of truth)
_dash = os.path.expanduser("~/.hermes/scripts/dashboard.py")
if os.path.exists(_dash):
    try:
        subprocess.run(["/usr/bin/python3", _dash],
                       capture_output=True, timeout=120, check=False)
    except Exception:
        pass

# 6b. PUBLISH right here, not on a separate hourly cron.
#
# This is the fix for a real staleness bug: `hourly_publish.sh` was scheduled at
# :10 while this tick -- the only thing that ever CLOSES a trade -- drifted to
# :23-:37 (an "every 60m" interval creeps later as each run takes 10-60s). The
# publish therefore always ran BEFORE the settlement that changes the winrate, so
# the public ring was permanently one tick behind: on 11 Dec the page said 46,4%
# (n=338) while the ledger, after the 15:37 tick closed four more trades, stood
# at 47,1% (n=342). Rebuilding in /tmp and syncing hours later cannot fix that
# ordering; the publisher has to follow the writer.
#
# sync_repo.sh exits 0 and prints "tidak ada perubahan" when the bytes are
# identical, so a tick that changed nothing cannot create an empty commit. In
# practice prices.json has usually moved, so this commits about once an hour --
# exactly the cadence the :10 job had, just correctly ordered after settlement.
_sync = os.path.expanduser("~/.hermes/scripts/sync_repo.sh")
if os.path.exists(_sync):
    try:
        import datetime as _dt
        _stamp = _dt.datetime.now(_dt.timezone(_dt.timedelta(hours=7)))
        subprocess.run(["bash", _sync,
                        "log: tick %s WIB" % _stamp.strftime("%d-%m %H:%M")],
                       capture_output=True, timeout=180, check=False)
    except Exception:
        pass

# 7. rebuild the chart page so its symbol buttons follow the open positions
_chart = os.path.expanduser("~/.hermes/scripts/chart_tv.py")
if os.path.exists(_chart):
    try:
        subprocess.run(["/usr/bin/python3", _chart],
                       capture_output=True, timeout=120, check=False)
    except Exception:
        pass
