#!/usr/bin/env python3
"""Clea paper-trading ledger.

Every signal Clea publishes gets recorded here and settled against live BingX
klines. No real money, no exchange keys — just an honest scoreboard.

Commands:
  scan  [--auto-open]   scan pairs for BOS+EMA setups, optionally open them
  open  --symbol --side --entry --sl --tp1 --tp2 --tp3
  update                settle open positions against live klines
  status                print ledger summary
"""
import argparse, json, os, sys, time, urllib.request
from datetime import datetime, timezone, timedelta

WIB = timezone(timedelta(hours=7))
BASE = "https://open-api.bingx.com/openApi/swap/v3/quote/klines"
TICKER = "https://open-api.bingx.com/openApi/swap/v2/quote/ticker"
LEDGER = os.path.expanduser("~/.hermes/cache/paper/ledger.json")

FEE_SIDE = 0.0005      # BingX perp taker, 5 bps per side

# Slippage: every fill is assumed WORSE than the level by this much ATR.
# Settling at the exact level (the old behaviour) makes the scoreboard
# systematically optimistic -- a stop is never filled at the stop price in a
# real market. Stops slip further than targets (they are market orders hit
# during a fast move), so they get the larger number.
SLIP_ENTRY_ATR  = 0.02
SLIP_STOP_ATR   = 0.05
SLIP_TARGET_ATR = 0.02

PUB = os.path.expanduser("~/.hermes/cache/charts/signals_latest.json")
RISK_PCT = 1.0         # % of equity risked per trade
START_EQUITY = 10_000.0
TP_SPLIT = (0.4, 0.3, 0.3)   # TP1 / TP2 / TP3 partial fills

# "Fully exited" test is RELATIVE, never absolute: each leg subtracts
# qty*frac from qty_remaining, and for qty in the thousands the float residue
# of 0.4+0.3+0.3 is ~1e-12 * qty. An absolute `<= 1e-12` therefore never fires
# on real sizes and the position stays "open" forever, inflating open risk.
QTY_EPS_FRAC = 1e-9
DEFAULT_PAIRS = ["BTC-USDT", "ETH-USDT", "SOL-USDT", "BNB-USDT", "XRP-USDT", "DOGE-USDT"]


# ---------- data ----------
def fetch_klines(symbol, interval="1h", limit=500, retries=3):
    """Fetch klines from BingX, retrying transient rate limits.

    BingX throttles bursts of requests (30 pairs in a tight loop trips it), so a
    single failure must not be read as "no data for this pair".
    """
    url = f"{BASE}?symbol={symbol}&interval={interval}&limit={limit}"
    last = None
    for attempt in range(retries):
        try:
            with urllib.request.urlopen(url, timeout=30) as r:
                d = json.load(r)
            if d.get("code") != 0:
                raise RuntimeError(f"BingX error {d.get('code')}: {d.get('msg')}")
            rows = d["data"]
            rows.sort(key=lambda x: x["time"])
            return [{
                "t": x["time"] // 1000,
                "o": float(x["open"]), "h": float(x["high"]),
                "l": float(x["low"]), "c": float(x["close"]), "v": float(x["volume"]),
            } for x in rows]
        except Exception as e:
            last = e
            if attempt + 1 < retries:
                time.sleep(1.5 * (attempt + 1))
    raise last


def fetch_price(symbol):
    with urllib.request.urlopen(f"{TICKER}?symbol={symbol}", timeout=20) as r:
        d = json.load(r)
    return float(d["data"]["lastPrice"])


# ---------- math ----------
def ema(vals, n):
    a = 2 / (n + 1)
    out = [None] * len(vals)
    if len(vals) < n:
        return out
    out[n - 1] = sum(vals[:n]) / n
    for i in range(n, len(vals)):
        out[i] = a * vals[i] + (1 - a) * out[i - 1]
    return out


def swings(rows, k=3):
    hi, lo = [], []
    for i in range(k, len(rows) - k):
        w = rows[i - k:i + k + 1]
        if rows[i]["h"] == max(x["h"] for x in w):
            hi.append(i)
        if rows[i]["l"] == min(x["l"] for x in w):
            lo.append(i)
    return hi, lo


# ---------- ledger ----------
def load():
    if not os.path.exists(LEDGER):
        return {"equity_start": START_EQUITY, "equity": START_EQUITY,
                "realized": 0.0, "open": [], "closed": []}
    with open(LEDGER) as f:
        return json.load(f)


def save(d):
    os.makedirs(os.path.dirname(LEDGER), exist_ok=True)
    tmp = LEDGER + ".tmp"
    with open(tmp, "w") as f:
        json.dump(d, f, indent=1)
    os.replace(tmp, LEDGER)


def open_position(d, symbol, side, entry, tp1, tp2, tp3, sl, interval="1h",
                  note="", opened_at=None, rr_note="", atr_ref=None, slip=None,
                  entry_slip_px=None, feats=None, version="v2"):
    # A worse entry fill is a worse PRICE, never a smaller risk: widening the
    # stop to keep risk constant would silently re-introduce the bug that made
    # the structural stop dead in the scanner.
    risk_per_unit = (sl - entry) if side == "short" else (entry - sl)
    if risk_per_unit <= 0:
        raise ValueError(f"invalid stop for {side}: entry={entry} sl={sl}")
    risk_usd = d["equity"] * RISK_PCT / 100
    qty = risk_usd / risk_per_unit
    pos = {
        "id": f"{symbol}-{interval}-{int(opened_at or time.time())}",
        "symbol": symbol, "interval": interval, "side": side,
        "entry": entry, "sl": sl, "sl_initial": sl,
        "tp": [tp1, tp2, tp3],
        "qty": qty, "qty_remaining": qty,
        "notional": qty * entry,
        "risk_usd": risk_usd,
        "opened_at": int(opened_at or time.time()),
        "opened_wib": datetime.fromtimestamp(int(opened_at or time.time()), WIB).strftime("%d-%m-%Y %H:%M:%S"),
        "filled": [0.0, 0.0, 0.0],
        "be_moved": False,
        "realized": 0.0,
        "fees": 0.0,
        "status": "open",
        "note": note,
        "rr_note": rr_note,
        "atr_ref": atr_ref,
        "slip": slip or {"entry": SLIP_ENTRY_ATR, "stop": SLIP_STOP_ATR,
                         "target": SLIP_TARGET_ATR},
        "entry_slip_px": entry_slip_px,
        "source": version,
        # Entry-time features, kept as NUMBERS. They used to live only inside the
        # human-readable `note` string, which meant no analysis could ever group
        # outcomes by them -- every attribution attempt returned zeros.
        "feats": feats or {},
        "marks": [],
    }
    d["open"].append(pos)
    return pos


def close_leg(d, pos, frac, price, reason, at=None):
    """Close `frac` of the original qty at `price`."""
    qty = pos["qty"] * frac
    if pos["side"] == "short":
        gross = qty * (pos["entry"] - price)
    else:
        gross = qty * (price - pos["entry"])
    fee = qty * (pos["entry"] + price) * FEE_SIDE
    net = gross - fee
    pos["realized"] += net
    pos["fees"] += fee
    pos["qty_remaining"] -= qty
    d["equity"] += net
    d["realized"] = d.get("realized", 0.0) + net
    pos["marks"].append({
        "at": int(at if at is not None else time.time()),
        "frac": frac, "price": round(price, 6),
        "reason": reason, "net_usd": round(net, 2),
    })


def settle(d):
    """Walk live klines from each position's open time; apply SL/TP in order."""
    changed = []
    for pos in list(d["open"]):
        rows = fetch_klines(pos["symbol"], pos["interval"], 1000)
        # entry happens at the CLOSE of the signal candle, so fills start on the next one
        after = [r for r in rows if r["t"] > pos["opened_at"]]
        if not after:
            continue
        # A position that already has legs filled (seeded/restored, or re-settled)
        # must not be replayed from opened_at: its stop may already sit at break-even,
        # which would trigger retroactively on bars that preceded the first fill.
        # Resume from the last recorded mark instead.
        if pos.get("marks"):
            resume_at = max(m["at"] for m in pos["marks"])
            after = [r for r in after if r["t"] > resume_at]
            if not after:
                continue
        # guard: if the API window does not reach the open time, we cannot settle.
        # Silently continuing would leave a position frozen forever with no warning.
        if rows and rows[0]["t"] > pos["opened_at"]:
            pos.setdefault("settle_warnings", []).append(
                f"kline window starts {rows[0]['t']} > opened_at {pos['opened_at']}")
            continue

        # MFE/MAE are the only way to answer "was the target too far?" without
        # guessing: the ledger records how far price actually went our way, at
        # the moment the position closes, so no later re-fetch is needed.
        entry_px = float(pos["entry"])
        risk_px = abs(float(pos.get("sl_initial") or pos["sl"]) - entry_px) or 1e-12
        mfe_r = pos.get("mfe_r") or 0.0
        mae_r = pos.get("mae_r") or 0.0

        for r in after:
            if pos["status"] != "open":
                break
            short = pos["side"] == "short"
            fav = ((entry_px - r["l"]) if short else (r["h"] - entry_px)) / risk_px
            adv = ((r["h"] - entry_px) if short else (entry_px - r["l"])) / risk_px
            if fav > mfe_r:
                mfe_r = fav
            if adv > mae_r:
                mae_r = adv

            # worst case first: stop before target inside the same candle
            slp = pos.get("slip", {})
            atr = pos.get("atr_ref") or 0.0
            hit_sl = (r["h"] >= pos["sl"]) if short else (r["l"] <= pos["sl"])
            if hit_sl:
                remaining_frac = pos["qty_remaining"] / pos["qty"]
                # a stop is a market order: it fills BEYOND the stop, not at it
                slip_px = pos["sl"] + slp.get("stop", 0.0)*atr*(1 if short else -1)
                close_leg(d, pos, remaining_frac, slip_px, "SL", at=r["t"])
                pos["qty_remaining"] = 0.0
                pos["status"] = "closed"
                pos["closed_at"] = r["t"]
                pos["exit_reason"] = "SL" if not pos["be_moved"] else "SL_BE"
                changed.append(pos["id"])
                break

            for i, tp in enumerate(pos["tp"]):
                if pos["filled"][i] > 0:
                    continue
                hit = (r["l"] <= tp) if short else (r["h"] >= tp)
                if hit:
                    # limit fill, but still not exactly at the level
                    slip_px = tp + slp.get("target", 0.0)*atr*(-1 if short else 1)
                    close_leg(d, pos, TP_SPLIT[i], slip_px, f"TP{i+1}", at=r["t"])
                    pos["filled"][i] = TP_SPLIT[i]
                    if i == 0 and not pos["be_moved"]:
                        pos["sl"] = pos["entry"]
                        pos["be_moved"] = True
                    changed.append(pos["id"])
                    if pos["qty_remaining"] <= pos["qty"] * QTY_EPS_FRAC:
                        pos["qty_remaining"] = 0.0
                        pos["status"] = "closed"
                        pos["closed_at"] = r["t"]
                        pos["exit_reason"] = f"TP{i+1}"
                        break

        if pos["status"] != "open":
            pos["mfe_r"] = round(mfe_r, 2)
            pos["mae_r"] = round(mae_r, 2)
            pos["pnl_usd"] = round(pos["realized"], 2)
            pos["pnl_r"] = round(pos["realized"] / pos["risk_usd"], 2) if pos["risk_usd"] else 0
            pos["pnl_pct"] = round(pos["realized"] / (pos["notional"] or 1) * 100, 2)
            d["closed"].append(pos)
            d["open"].remove(pos)
    return changed


# ---------- scan ----------
def chart_safety_ok(rows):
    return len(rows) >= 120


def atr14(rows):
    """ATR(14) per bar, None until enough history."""
    out = [None] * len(rows)
    n = 14
    for i in range(n, len(rows)):
        trs = []
        for k in range(i - n + 1, i + 1):
            h, l, pc = rows[k]["h"], rows[k]["l"], rows[k - 1]["c"]
            trs.append(max(h - l, abs(h - pc), abs(l - pc)))
        out[i] = sum(trs) / n
    return out


def scan(symbol, interval="1h", min_stop_atr=2.5, max_stop_atr=4.0):
    rows = fetch_klines(symbol, interval, 500)
    if not chart_safety_ok(rows):
        return None
    closes = [r["c"] for r in rows]
    e7, e21, e50 = ema(closes, 7), ema(closes, 21), ema(closes, 50)
    atr = atr14(rows)
    hi, lo = swings(rows)
    n = len(rows) - 2
    i = n
    if not hi or not lo or not atr[i]:
        return None

    past_h = [j for j in hi if j < i]
    past_l = [j for j in lo if j < i]
    if not past_h or not past_l:
        return None

    last_hi = rows[past_h[-1]]["h"]
    last_lo = rows[past_l[-1]]["l"]
    c, p = closes[i], closes[i - 1]

    bull = c > last_hi and p <= last_hi and e7[i] > e21[i] > e50[i]
    bear = c < last_lo and p >= last_lo and e7[i] < e21[i] < e50[i]
    if not (bull or bear):
        return None

    side = "long" if bull else "short"
    entry = c
    if side == "long":
        stop = min(rows[j]["l"] for j in past_l[-4:])
        risk = entry - stop
        tps = [entry + risk, entry + 2 * risk, entry + 3 * risk]
    else:
        stop = max(rows[j]["h"] for j in past_h[-4:])
        risk = stop - entry
        tps = [entry - risk, entry - 2 * risk, entry - 3 * risk]
    if risk <= 0:
        return None
    # stop must sit on the correct side of price
    if side == "long" and stop >= entry:
        return None
    if side == "short" and stop <= entry:
        return None

    # NOTE: tps are defined as multiples of `risk`, so RR(TP1) is always exactly
    # 1.0. A `min_rr` filter therefore rejects 100% of setups — that bug kept the
    # hourly cron silent for its whole life. Gate on stop width instead.
    sl_atr = risk / atr[i] if atr[i] else float("inf")
    if not (min_stop_atr <= sl_atr <= max_stop_atr):
        return None
    return {"symbol": symbol, "interval": interval, "side": side,
            "entry": entry, "sl": stop, "tp": tps,
            "risk": risk, "rr": 1.0, "sl_atr": round(sl_atr, 2),
            "ema": (e7[i], e21[i], e50[i])}


def load_feed(max_age_min=45, path=None):
    """Read the scanner's published signal feed.

    One scan, two consumers: the chat report and this ledger read the SAME
    file, so the scoreboard can never quietly measure a different strategy
    than the one being published. Returns (payload, error).

    max_age_min is deliberately tight. A feed left on disk outlives a reboot:
    after the 09:47-10:36 outage the next tick would have opened positions from
    a signal published an hour earlier, filling at entry_lo/entry_hi -- prices
    that no longer exist. Healthy cadence is scan :05, tick :08, so 45 minutes
    still absorbs cron lateness while refusing a dead hour.
    """
    import datetime as _dt
    src = path or PUB
    if not os.path.exists(src):
        return None, "feed belum ada (scanner belum pernah jalan)"
    try:
        with open(src) as f:
            d = json.load(f)
    except Exception as e:
        return None, "feed tidak terbaca: %s" % e
    age = (time.time() - float(d.get("generated_at") or 0)) / 60.0
    if age > max_age_min:
        return None, "feed kedaluwarsa %.0f menit (batas %d)" % (age, max_age_min)
    return d, None


def _fingerprint(sig):
    """Anchor identity on the structural level, not the pair name."""
    return (sig["sym"], sig["side"], round(float(sig["sl"]), 6), round(float(sig["tp"][0]), 6))


# How far a re-derived level may drift and still count as "the same setup".
# 0.3% of price is ~1/15 of a typical stop (median stop here is 4-5% from
# entry), so genuinely new levels -- which differ by a tenth of a stop or more
# -- still pass; only recomputation noise on the SAME swing gets caught.
# Measured on the closed book: 0.3% would have blocked 35 v2 entries worth
# +$3.0k / +14.2R, all of which were the same move counted twice. Tighter
# (0.2%) still catches 24 of them, looser (1%) starts eating distinct setups.
DUP_TOL = 0.003
SEEN_TTL_DAYS = 7


def _geom(sig):
    return (sig["sym"], sig["side"], float(sig["sl"]), float(sig["tp"][0]))


def _same_level(a, b):
    """Same pair, same direction, and both levels within DUP_TOL of each other."""
    if a[0] != b[0] or a[1] != b[1]:
        return False
    for x, y in ((a[2], b[2]), (a[3], b[3])):
        if not y or abs(x - y) / max(abs(y), 1e-12) > DUP_TOL:
            return False
    return True


def _seen_geom(key):
    """Parse a `seen` key back into geometry, or None if it is not parseable.

    Two formats are in the wild: the current 5-field
    `book|SYM|side|sl|tp1`, and legacy 4-field `SYM|side|sl|tp1` written
    before seen was scoped per book. Legacy keys are treated as book-agnostic:
    they were created when one fingerprint blocked both scoreboards, and
    pretending otherwise would free levels that were already traded.
    """
    p = key.split("|")
    try:
        if len(p) == 5:
            return p[0], p[1], p[2], float(p[3]), float(p[4])
        if len(p) == 4:
            return "*", p[0], p[1], float(p[2]), float(p[3])
    except ValueError:
        return None
    return None


def _closed_taken(d, sig, version):
    """Durable fallback: the closed book is the permanent record.

    `seen` is a 7-day ring that a restore-from-backup can wipe, and a wiped
    ring means the next scan happily reopens every level it took last week.
    The closed list carries the same geometry plus its book, so the rule can
    always be re-derived from it. Symbols are compared as CONTRACTS here (the
    ledger stores TAO-USDT, the feed says TAO/USDT).
    """
    g = _geom(sig)
    c_sym = _api_symbol(sig["sym"], sig.get("api_sym")).upper()
    cutoff = time.time() - SEEN_TTL_DAYS * 86400
    for c in d.get("closed", []):
        if c.get("source") != version:
            continue
        if (c.get("opened_at") or 0) < cutoff:
            continue
        sl = c.get("sl_initial") or c.get("sl")
        tp = c.get("tp") or []
        if not sl or not tp:
            continue
        if _same_level((c.get("symbol", "").upper(), (c.get("side") or "").lower(),
                        float(sl), float(tp[0])),
                       (c_sym, sig["side"].lower(), g[2], g[3])):
            return True
    return False


def _already_taken(seen, sig, version):
    """True if this book already took this exact level (within DUP_TOL).

    Exact-string matching was the hole: a level recomputed a hair apart
    (0.1402 vs 0.14021) produced a new fingerprint and reopened the same
    trade. `d["seen"]` is shared by the v2 and v3 books, so the scan is
    filtered to this book -- otherwise whichever book ran first would
    starve the twin of the identical signal and the trade-for-trade
    comparison would silently be between two different samples.
    """
    g = _geom(sig)
    for k in seen:
        s = _seen_geom(k)
        if not s:
            continue
        if s[0] not in ("*", version):
            continue
        if _same_level((s[1], s[2], s[3], s[4]), g):
            return True
    return False


def _api_symbol(sym, feed_sym=None):
    """Resolve the BingX contract symbol for a display label.

    The feed carries the real contract name (`api_sym`) because a display label
    is not a contract: TRUMP/USDT is really TRUMPSOL-USDT, GRAM/USDT is
    GRAMTON-USDT, and MASK/ONE have two live contracts sharing one label. Only
    fall back to string substitution for legacy rows with no feed origin.
    A settlement that fails on every tick is worse than a loud failure: the
    position freezes forever and the equity line silently keeps the old value.
    """
    if feed_sym:
        return feed_sym
    return sym.replace("/", "-")


def open_from_feed(d, max_open=6, feed_path=None, version="v2"):
    """Open paper positions from the published feed.

    Returns (opened, err, skipped). `skipped` used to be built and then
    discarded (`return opened, None`), so a scan that rejected every signal
    looked identical to a scan with no signals — the one thing the README says
    a report must never be ambiguous about.
    """
    feed, err = load_feed(path=feed_path)
    if err:
        return [], err, []
    seen = d.setdefault("seen", {})
    opened, skipped = [], []

    # Third gate, on the artifact itself. The scanner now writes an empty feed
    # during quiet hours, but a feed written at 22:59 could still be sitting on
    # disk when the tick runs at 23:05 -- and a stale feed plus a restarted
    # process (which resets `last_feed`) is exactly how a quiet-hours position
    # would slip through. Checked here rather than only in the caller so that
    # any future caller inherits the rule.
    if feed.get("quiet"):
        return [], None, ["feed ditandai jam tenang"]
    # Only one batch per published scan. Otherwise a second tick reads the same
    # feed, finds the first 6 already seen, and quietly opens the NEXT 6 signals
    # from the same hour — doubling exposure on a scan that was never meant to
    # open more than max_open positions.
    feed_id = str(feed.get("generated_at")) + "|" + version
    if d.get("last_feed") == feed_id:
        return [], None, []
    d["last_feed"] = feed_id
    for sig in feed.get("signals", []):
        if len(opened) >= max_open:
            skipped.append("cap %d posisi baru per tick" % max_open)
            break
        key = "|".join([version] + [str(x) for x in _fingerprint(sig)])
        # Tolerance match, per book: a re-derived level a hair away is the same
        # trade, and v2 must not consume v3's copy of the identical signal.
        if (key in seen or _already_taken(seen, sig, version)
                or _closed_taken(d, sig, version)):
            continue
        # Compare CONTRACT to CONTRACT. The guard used to compare the ledger's
        # api symbol ("DGAI-USDT") with the feed's display label ("DGAI/USDT"),
        # so it never matched and never fired: 7 concurrent AR-USDT shorts were
        # open at once, all of them "already had an open position".
        # Scoped per book on purpose: v2 and v3 are two scoreboards meant to be
        # compared trade-for-trade. If a v2 position blocked v3, the shadow book
        # would silently become "pairs v2 did not already take" — a sample
        # selected by the other strategy, which is exactly what makes a
        # comparison meaningless.
        api_sym = _api_symbol(sig["sym"], sig.get("api_sym"))
        if any(o["symbol"] == api_sym and o.get("source") == version
               for o in d["open"]):
            skipped.append("%s sudah punya posisi terbuka" % sig["sym"])
            continue
        # ATR is recoverable from the published geometry: risk/ATR is known.
        risk_units = abs(float(sig["sl"]) - float(sig["entry_lo"] if sig["side"]=="SHORT" else sig["entry_hi"]))
        atr_val = risk_units / float(sig["stop_atr"]) if float(sig["stop_atr"]) else 0.0
        side = "short" if sig["side"] == "SHORT" else "long"
        # Worst-case zone fill, then pay entry slippage on top.
        base = float(sig["entry_lo"]) if side == "short" else float(sig["entry_hi"])
        entry = base - SLIP_ENTRY_ATR*atr_val if side == "short" else base + SLIP_ENTRY_ATR*atr_val
        pos = open_position(d, _api_symbol(sig["sym"], sig.get("api_sym")), side, entry,
                            float(sig["tp"][0]), float(sig["tp"][1]), float(sig["tp"][2]),
                            float(sig["sl"]), interval="1h",
                            note=f"v2 {sig.get('bind','')} | TP {sig.get('tp_basis','')} | fee {sig.get('fee_r',0):.2f}R",
                            atr_ref=atr_val,
                            version=version,
                            feats={"stop_tp1_r": sig.get("stop_tp1_r"),
                                   "zone_width_atr": sig.get("zone_width_atr"),
                                   "score": sig.get("score"),
                                   "n_struct": sig.get("n_struct"),
                                   "bind": sig.get("bind"),
                                   "tp_basis": sig.get("tp_basis"),
                                   "stop_atr": sig.get("stop_atr"),
                                   "fee_r": sig.get("fee_r"),
                                   "rr": sig.get("rr"),
                                   "fib_kind": sig.get("fib_kind"),
                                   "fib_label": sig.get("fib_label"),
                                   "fib_near": sig.get("fib_near"),
                                   "fib_far": sig.get("fib_far"),
                                   # 4H context at entry. Without these the veto
                                   # cannot be evaluated afterwards: a filter that
                                   # leaves no trace is indistinguishable from one
                                   # that never fired.
                                   "tf4_bias": sig.get("tf4_bias"),
                                   "tf4_verdict": sig.get("tf4_verdict"),
                                   "tf4_stretch": sig.get("tf4_stretch")})
        seen[key] = int(time.time())
        opened.append(pos)
    cutoff = int(time.time()) - SEEN_TTL_DAYS*86400
    for k in [k for k, v in seen.items() if v < cutoff]:
        seen.pop(k, None)
    return opened, None, skipped


def wib_stamp(ts):
    """Epoch seconds -> 'dd-mm-yyyy HH:MM' in WIB, for report labels."""
    if not ts:
        return "-"
    return datetime.fromtimestamp(
        int(ts), timezone(timedelta(hours=7))
    ).strftime("%d-%m-%Y %H:%M")


def fmt(x):
    """Indonesian style: thousands '.', decimal ','."""
    return f"{x:,.2f}".replace(",", "\x00").replace(".", ",").replace("\x00", ".")


def fmt_price(x):
    """Adaptive decimals so sub-$1 coins don't collapse entry/SL/TP into one number."""
    ax = abs(x)
    if ax >= 1000:
        s = f"{x:,.2f}"
    elif ax >= 100:
        s = f"{x:,.3f}"
    elif ax >= 1:
        s = f"{x:,.4f}"
    elif ax >= 0.01:
        s = f"{x:,.5f}"
    else:
        s = f"{x:,.8f}"
    return s.replace(",", "\x00").replace(".", ",").replace("\x00", ".")


def pct(x):
    return f"{x:+.2f}".replace(".", ",") + "%"


# ---------- commands ----------
def cmd_scan(args):
    d = load()
    print(f"equity {fmt(d['equity'])} USD | open {len(d['open'])} | closed {len(d['closed'])}")
    found = []
    for sym in args.pairs:
        try:
            s = scan(sym, args.interval, args.min_stop_atr, args.max_stop_atr)
        except Exception as e:
            print(f"  {sym}: error {e}")
            continue
        if s:
            found.append(s)
            print(f"  SETUP {sym} {s['side'].upper()} entry={fmt(s['entry'])} sl={fmt(s['sl'])} "
                  f"tp={[round(t,2) for t in s['tp']]} sl_atr={s['sl_atr']}")
        else:
            print(f"  {sym}: no setup")
    if args.auto_open and found:
        for s in found:
            if any(p["symbol"] == s["symbol"] and p["status"] == "open" for p in d["open"]):
                print(f"  skip {s['symbol']}: already open")
                continue
            pos = open_position(d, s["symbol"], s["side"], s["entry"],
                                s["tp"][0], s["tp"][1], s["tp"][2], s["sl"],
                                interval=s["interval"],
                                note=f"BOS+EMA {s['interval']} | rr1={s['rr']}")
            print(f"  OPENED paper {s['symbol']} {s['side']} qty={pos['qty']:.6f} risk={fmt(pos['risk_usd'])} USD")
        save(d)
    return found


def cmd_update(args):
    d = load()
    changed = settle(d)
    save(d)
    if changed:
        print(f"settled {len(set(changed))} position(s)")
    else:
        print("no fills yet")
    for p in d["open"]:
        px = fetch_price(p["symbol"])
        unreal = (p["qty_remaining"] * (p["entry"] - px)) if p["side"] == "short" \
                 else (p["qty_remaining"] * (px - p["entry"]))
        print(f"  OPEN {p['symbol']} {p['side']} entry={fmt(p['entry'])} now={fmt(px)} "
              f"unreal={fmt(unreal)} USD sl={fmt(p['sl'])}")
    for p in d["closed"][-5:]:
        print(f"  CLOSED {p['symbol']} {p['side']} {p['exit_reason']} "
              f"pnl={fmt(p['pnl_usd'])} USD ({p.get('pnl_r')}R)")


def cmd_open(args):
    d = load()
    if any(p["symbol"] == args.symbol and p["status"] == "open" for p in d["open"]):
        print(f"already open on {args.symbol}")
        return
    span = abs(args.entry - args.sl)
    if span <= 0:
        print("invalid stop: entry == sl")
        return
    pos = open_position(d, args.symbol, args.side, args.entry,
                        args.tp1, args.tp2, args.tp3, args.sl,
                        interval=args.interval, note=args.note or "manual")
    save(d)
    print(f"OPENED {args.symbol} {args.side} qty={pos['qty']:.6f} "
          f"notional={fmt(pos['notional'])} risk={fmt(pos['risk_usd'])} USD")
    _archive_async([args.symbol])


def _archive_async(symbols):
    """Archive the setup of freshly opened symbol(s) without blocking the caller.

    Same contract as the hook in paper_tick.py: a screenshot must never delay or
    fail a trade, so this fires and forgets. Called from the manual `open` path
    too -- "tiap aku atau kamu trading, setup-nya disimpan" covers both.
    """
    try:
        import subprocess
        import time as _t
        logdir = os.path.expanduser("~/.hermes/cache/setups")
        os.makedirs(logdir, exist_ok=True)
        fh = open(os.path.join(logdir, "archive_new.out"), "a")
        fh.write(f"\n--- {_t.strftime('%Y-%m-%d %H:%M:%S')} manual: {','.join(symbols)}\n")
        fh.flush()
        subprocess.Popen(
            ["/usr/bin/python3",
             os.path.join(os.path.dirname(os.path.abspath(__file__)), "archive_new.py")]
            + list(symbols),
            stdout=fh, stderr=subprocess.STDOUT, start_new_session=True,
            cwd=os.path.dirname(os.path.abspath(__file__)),
        )
    except Exception as exc:
        print(f"warning: setup archive not started: {exc}")


def cmd_status(args):
    d = load()
    closed = d["closed"]
    wins = sum(1 for p in closed if p.get("pnl_usd", 0) > 0)
    total_r = sum(p.get("pnl_r", 0) for p in closed)
    print(f"start {fmt(d['equity_start'])} -> now {fmt(d['equity'])} "
          f"({pct((d['equity']/d['equity_start']-1)*100)})")
    print(f"closed {len(closed)} | open {len(d['open'])} | "
          f"winrate {(wins/len(closed)*100 if closed else 0):.1f}% | total {total_r:.2f}R")
    for p in closed:
        print(f"  {p['opened_wib']} {p['symbol']:9s} {p['side']:5s} {p['exit_reason']:8s} "
              f"{fmt(p['pnl_usd']):>10s} USD  {p.get('pnl_r',0):>6.2f}R")


def main():
    ap = argparse.ArgumentParser()
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("scan")
    s.add_argument("--pairs", nargs="*", default=DEFAULT_PAIRS)
    s.add_argument("--interval", default="1h")
    s.add_argument("--min-stop-atr", type=float, default=2.5)
    s.add_argument("--max-stop-atr", type=float, default=4.0)
    s.add_argument("--auto-open", action="store_true")
    s.set_defaults(func=cmd_scan)

    u = sub.add_parser("update")
    u.set_defaults(func=cmd_update)

    o = sub.add_parser("open")
    o.add_argument("--symbol", required=True)
    o.add_argument("--side", required=True, choices=["long", "short"])
    o.add_argument("--entry", type=float, required=True)
    o.add_argument("--sl", type=float, required=True)
    o.add_argument("--tp1", type=float, required=True)
    o.add_argument("--tp2", type=float, required=True)
    o.add_argument("--tp3", type=float, required=True)
    o.add_argument("--interval", default="1h")
    o.add_argument("--note", default="")
    o.set_defaults(func=cmd_open)

    st = sub.add_parser("status")
    st.set_defaults(func=cmd_status)

    a = ap.parse_args()
    a.func(a)


if __name__ == "__main__":
    main()
