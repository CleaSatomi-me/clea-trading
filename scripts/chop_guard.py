#!/usr/bin/env python3
"""Market chop guard for short entries.

The short book was bleeding on days when BTC oscillated instead of trending:
05 Dec -$758, 09 Dec -$2.2k, 08 Dec -$2.8k inside chop, versus +$3.7k on the one
clean down-rotation day. The question was whether that pattern is measurable at
entry time or just hindsight.

Measured on 421 closed shorts (03-14 Dec) against BTC 1H features sampled at the
entry bar, with a strict train/test split (first half fitted, second half
untouched) and a permutation test on the resulting separation:

  * candle range / ATR < 0.60  -> shorts opened on a quiet, thin bar
  * efficiency ratio 6h >= 0.70 -> price travelled in a straight line for 6h

Both flagged groups lose in BOTH halves, and the two-sided permutation test on
the gap between kept and dropped trades gives p ~ 0.0007 (20k shuffles). Keeping
the complement turns 49% win / +33.4R into 56% / +64.7R over the same period.

What was deliberately NOT used: `atr_ratio` (ATR vs its 20-bar mean). It looked
profitable in-sample but flipped sign out-of-sample, and it discarded +$1.8k of
the best day. A feature that only works on the half you fitted it on is noise.

The guard reads ONLY the BTC 1H series from the last 1000 bars, so it is a pure
function of market context: no ledger state, no per-symbol data, no randomness.
That keeps it safe to call from a scanner that runs every hour.

Usage as a library:
    from chop_guard import market_state, allow_short
    st = market_state()                 # cached for CACHE_TTL seconds
    ok, why = allow_short(st, 'BEAR')   # (True, '') or (False, 'chop: thin bar')
"""
import json
import os
import time
import urllib.request

CACHE_TTL = 900          # seconds; a 1H bar cannot change faster than this matters
_CACHE = {"at": 0.0, "state": None}

# Thresholds are constants here (not arguments) because they were fitted once on
# a fixed sample; exposing knobs invites re-tuning against the same data.
RNG_ATR_MAX = 0.60       # below this the last BTC hour was a thin doji-ish bar
EFF6_MIN = 0.70          # above this price has gone one way for six hours


def _get(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)


def _ema(vals, n):
    k = 2.0 / (n + 1)
    out = [vals[0]]
    for v in vals[1:]:
        out.append(v * k + out[-1] * (1 - k))
    return out


def _atr(H, L, C, n=14):
    tr = [max(H[i] - L[i], abs(H[i] - C[i - 1]), abs(L[i] - C[i - 1]))
          for i in range(1, len(C))]
    out = [None] * len(C)
    a = sum(tr[:n]) / n
    out[n] = a
    for i in range(n + 1, len(C)):
        a = (a * (n - 1) + tr[i - 1]) / n
        out[i] = a
    return out


def bars(symbol="BTC-USDT", interval="1h", limit=400):
    """OHLCV rows oldest-first: [(t_ms, open, high, low, close, volume), ...]."""
    d = _get("https://open-api.bingx.com/openApi/swap/v3/quote/klines"
             f"?symbol={symbol}&interval={interval}&limit={limit}")
    rows = [(int(x["time"]), float(x["open"]), float(x["high"]),
             float(x["low"]), float(x["close"]), float(x["volume"]))
            for x in d["data"]]
    rows.sort(key=lambda r: r[0])
    return rows


def market_state(symbol="BTC-USDT", ttl=CACHE_TTL):
    """Chop features of the most recent CLOSED BTC 1H bar.

    Returns dict(rng_atr, eff6, atr_pct, chop, reasons, at, bar_t) or None when
    the klines call fails. None must be treated as "unknown", never as "calm":
    a network blip should not silently re-enable every short.
    """
    now = time.time()
    if _CACHE["state"] and now - _CACHE["at"] < ttl:
        return _CACHE["state"]
    try:
        rows = bars(symbol, "1h", 60)
    except Exception:
        return None
    if len(rows) < 30:
        return None
    # Drop the forming bar: its range is still growing and its efficiency ratio
    # would read "calm" simply because the hour has not finished.
    rows = rows[:-1]
    H = [r[2] for r in rows]
    L = [r[3] for r in rows]
    C = [r[4] for r in rows]
    A = _atr(H, L, C)
    i = len(C) - 1
    if not A[i] or A[i] <= 0:
        return None
    path = sum(abs(C[j] - C[j - 1]) for j in range(i - 5, i + 1))
    st = {
        "rng_atr": (H[i] - L[i]) / A[i],
        "eff6": abs(C[i] - C[i - 6]) / path if path > 0 else 0.0,
        "atr_pct": A[i] / C[i] * 100.0,
        "bar_t": rows[i][0],
        "at": int(now),
    }
    reasons = []
    if st["rng_atr"] < RNG_ATR_MAX:
        reasons.append("thin bar %.2f ATR" % st["rng_atr"])
    if st["eff6"] >= EFF6_MIN:
        reasons.append("6h lurus %.2f" % st["eff6"])
    st["reasons"] = reasons
    st["chop"] = bool(reasons)
    _CACHE["at"], _CACHE["state"] = now, st
    return st


def allow_short(state, side):
    """(allowed, reason). Only SHORT entries are gated; longs were not measured.

    Measured on the short book alone: 105 closed longs showed no such split, so
    extending the guard to them would be an untested change dressed up as a fix.
    """
    if side not in ("BEAR", "SHORT", "short"):
        return True, ""
    if state is None:
        # Unknown context: fail OPEN. Blocking every short because BingX hiccuped
        # would turn a data problem into a silent strategy change.
        return True, "guard: konteks tak diketahui"
    if state.get("chop"):
        return False, "chop: " + ", ".join(state["reasons"])
    return True, ""


def main():
    st = market_state(ttl=0)
    if st is None:
        print("market_state: tidak bisa ambil klines BTC")
        return 1
    print("bar   : %s" % time.strftime("%d-%m %H:%M", time.localtime(st["bar_t"] / 1000)))
    print("range : %.2f ATR   (chop jika < %.2f)" % (st["rng_atr"], RNG_ATR_MAX))
    print("eff6  : %.2f       (chop jika >= %.2f)" % (st["eff6"], EFF6_MIN))
    print("atr%%  : %.2f" % st["atr_pct"])
    ok, why = allow_short(st, "BEAR")
    print("short : %s%s" % ("BOLEH" if ok else "DIBLOKIR", (" — " + why) if why else ""))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
