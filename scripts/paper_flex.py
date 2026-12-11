"""Flexible setup scanner — pending entries at structural retest levels.

Why this exists: scan() only fires when the breakout candle closes on THIS bar.
With 30 pairs and ~35-65 breakouts per 1000 bars, that means most hourly runs
return nothing. The market can be trending for days without printing a fresh
breakout, so the scanner sits silent while an obvious pullback setup is visible.

This module announces a PENDING setup instead: bias from EMA stack, entry zone at
the nearest structural retest level, stop beyond structure with an ATR floor, and
targets taken from structure or R multiples.

Blended R: TP split is 0.4/0.3/0.3 at 1R/2R/3R, so a full win pays
0.4*1 + 0.3*2 + 0.3*3 = 1.9R. That is the number worth reporting, not the 1.0R
that TP1 alone implies.
"""
import sys, os
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import paper_trade as pt

TP_SPLIT = (0.4, 0.3, 0.3)
BLENDED_R = sum(f * (i + 1) for i, f in enumerate(TP_SPLIT))  # 1.9


def scan_flex(symbol, interval="1h", min_stop_atr=1.02, max_stop_atr=3.0,
              max_dist_atr=8.0, stop_buffer_atr=1.1):
    """Return a pending setup, or None.

    entry_lo/entry_hi is where we want to be filled, not where price is now.
    `dist_atr` says how far the level sits, so a caller can drop stale levels.
    """
    rows = pt.fetch_klines(symbol, interval, 500)
    if not pt.chart_safety_ok(rows):
        return None
    closes = [r["c"] for r in rows]
    e7, e21, e50 = pt.ema(closes, 7), pt.ema(closes, 21), pt.ema(closes, 50)
    atr = pt.atr14(rows)
    hi, lo = pt.swings(rows)
    i = len(rows) - 2
    if not hi or not lo or not atr[i]:
        return None
    price = closes[i]
    a = atr[i]

    bull = e7[i] > e21[i] > e50[i]
    bear = e7[i] < e21[i] < e50[i]
    if not (bull or bear):
        return None
    side = "long" if bull else "short"

    past_h = [j for j in hi if j < i]
    past_l = [j for j in lo if j < i]
    if not past_h or not past_l:
        return None

    if side == "short":
        # resistance to sell into: nearest pivot high or EMA above price
        cands = [rows[j]["h"] for j in past_h[-6:] if rows[j]["h"] > price * 1.001]
        cands += [v for v in (e21[i], e50[i]) if v > price * 1.001]
        if not cands:
            return None
        lvl = min(cands)
        entry_hi, entry_lo = lvl + a * 0.10, lvl - a * 0.10
        if entry_lo <= price:
            return None
        # stop sits just beyond the level it is invalidating, not at a distant
        # pivot: in a trend the last 4 swing highs can be 5+ ATR away, which
        # makes every setup unplaceable. Structure only tightens, never widens.
        buffer_sl = entry_hi + a * stop_buffer_atr
        struct_sl = max(rows[j]["h"] for j in past_h[-4:])
        sl = max(struct_sl * 1.002, buffer_sl)
        if (sl - entry_lo) / a > max_stop_atr:
            sl = buffer_sl
    else:
        cands = [rows[j]["l"] for j in past_l[-6:] if rows[j]["l"] < price * 0.999]
        cands += [v for v in (e21[i], e50[i]) if v < price * 0.999]
        if not cands:
            return None
        lvl = max(cands)
        entry_lo, entry_hi = lvl - a * 0.10, lvl + a * 0.10
        if entry_hi >= price:
            return None
        buffer_sl = entry_lo - a * stop_buffer_atr
        struct_sl = min(rows[j]["l"] for j in past_l[-4:])
        sl = min(struct_sl * 0.998, buffer_sl)
        if (entry_hi - sl) / a > max_stop_atr:
            sl = buffer_sl

    worst = entry_hi if side == "long" else entry_lo
    risk = (worst - sl) if side == "long" else (sl - worst)
    if risk <= 0:
        return None
    stop_atr = risk / a
    if not (min_stop_atr <= stop_atr <= max_stop_atr):
        return None

    dist_atr = abs(lvl - price) / a
    if dist_atr > max_dist_atr:
        return None

    tps = ([worst + risk * k for k in (1, 2, 3)] if side == "long"
           else [worst - risk * k for k in (1, 2, 3)])
    return {
        "symbol": symbol, "interval": interval, "side": side,
        "price": price, "level": lvl,
        "entry_lo": entry_lo, "entry_hi": entry_hi,
        "sl": sl, "tp": tps, "risk": risk,
        "stop_atr": round(stop_atr, 2), "dist_atr": round(dist_atr, 2),
        "blended_r": round(BLENDED_R, 2),
        "ema": (e7[i], e21[i], e50[i]),
    }


if __name__ == "__main__":
    pairs = sys.argv[1:] or [
        "BTC-USDT", "ETH-USDT", "SOL-USDT", "BNB-USDT", "XRP-USDT", "DOGE-USDT",
        "ADA-USDT", "AVAX-USDT", "LINK-USDT", "LTC-USDT", "DOT-USDT", "TRX-USDT",
        "NEAR-USDT", "APT-USDT", "ARB-USDT", "OP-USDT", "SUI-USDT", "TIA-USDT",
        "FIL-USDT", "AAVE-USDT", "UNI-USDT", "ATOM-USDT", "INJ-USDT", "SEI-USDT",
        "ICP-USDT", "ETC-USDT", "WIF-USDT", "POL-USDT", "1000PEPE-USDT", "MNT-USDT"]
    found = []
    for s in pairs:
        try:
            r = scan_flex(s)
        except Exception as e:
            print(f"{s}: {e}")
            continue
        if r:
            found.append(r)
    found.sort(key=lambda x: x["dist_atr"])
    for r in found:
        print(f"{r['symbol']:12} {r['side']:5} now={r['price']:<12.6g} "
              f"entry={r['entry_lo']:.6g}-{r['entry_hi']:.6g} sl={r['sl']:.6g} "
              f"sl_atr={r['stop_atr']:<5} dist={r['dist_atr']}ATR")
    print(f"-> {len(found)} pending setup")
