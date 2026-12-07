#!/usr/bin/env python3
"""Fibonacci retracement as an entry-location filter, applied only after a break
of structure (BOS) or change of character (CHoCH).

The idea is narrow on purpose. After a BOS the impulse leg is defined: it starts
at the swing that produced the break and ends at the level that broke. Price
usually retraces into that leg before continuing. The "golden pocket" (0.5-0.786)
is where continuation entries have the best risk/reward, because the stop sits
behind the origin of the move rather than in open air.

So Fibonacci here does NOT generate targets or signals. It answers one question:
is the entry zone the scanner already picked actually sitting inside the
retracement of the leg that just broke structure? If the zone is at 0.1 (price
chasing the breakout) or at 0.95 (price almost back at the origin, structure
failing), the setup is a different trade than the one the BOS implied.

Both BOS and CHoCH are treated the same for the fib leg -- the difference is
semantic (BOS = continuation, CHoCH = reversal) and is recorded, not filtered.
Filtering on the label would be guessing; the sweep below measures instead.
"""

GOLD_LO, GOLD_HI = 0.500, 0.786   # classic golden pocket
LEVELS = (0.236, 0.382, 0.500, 0.618, 0.705, 0.786, 0.886)


def levels(origin, terminus, side):
    """Retracement prices for a leg, keyed by ratio from the terminus back."""
    out = {}
    span = abs(terminus - origin)
    for p in LEVELS:
        out[p] = (terminus - span * p) if side == "BULL" else (terminus + span * p)
    return out


def impulse_leg(H, L, hi_idx, lo_idx, i, side, lookback=60):
    """Find the leg that produced the break.

    BULL: origin = lowest low since the swing low that preceded the break,
          terminus = the highest high up to now.
    BEAR: mirror.

    Returns (origin, terminus, leg_bars) or None when no leg is coherent.
    A leg shorter than 3 bars or narrower than 0.5% is noise, not a leg.
    """
    start = max(0, i - lookback)
    if side == "BULL":
        cand = [j for j in lo_idx if start <= j < i]
        if not cand:
            return None
        o = min(cand, key=lambda j: L[j])
        origin = L[o]
        terminus = max(H[start:i + 1])
        leg_bars = i - o
    else:
        cand = [j for j in hi_idx if start <= j < i]
        if not cand:
            return None
        o = max(cand, key=lambda j: H[j])
        origin = H[o]
        terminus = min(L[start:i + 1])
        leg_bars = i - o

    span = abs(terminus - origin)
    if leg_bars < 3 or origin <= 0:
        return None
    if span / origin < 0.005:      # under 0.5% is not an impulse
        return None
    return origin, terminus, leg_bars


def zone_ratio(level_px, origin, terminus, side):
    """Where a price sits on the leg, as a retracement ratio."""
    span = abs(terminus - origin)
    if span <= 0:
        return None
    if side == "BULL":
        return (terminus - level_px) / span
    return (level_px - terminus) / span


def overlap_ratio(lo, hi, origin, terminus, side):
    """Retracement range covered by an entry zone [lo, hi].

    Returns (near_ratio, far_ratio): the two edges of the zone expressed as
    retracement of the leg. A zone from 0.42 to 0.71 reports roughly that.
    """
    a = zone_ratio(hi if side == "BULL" else lo, origin, terminus, side)
    b = zone_ratio(lo if side == "BULL" else hi, origin, terminus, side)
    if a is None or b is None:
        return None
    return (min(a, b), max(a, b))


def classify(near, far):
    """Which part of the leg the entry zone occupies."""
    if far < GOLD_LO:
        return "di_atas_golden"        # zone above 0.5 -> chasing the breakout
    if near > GOLD_HI:
        return "di_bawah_golden"       # zone past 0.786 -> structure too damaged
    if near >= GOLD_LO and far <= GOLD_HI:
        return "golden"                # fully inside 0.5-0.786
    if near >= 0.618 and far <= 0.786:
        return "sweet_spot"            # inside 0.618-0.786
    return "sebagian_golden"           # overlaps but spills outside


def check(H, L, hi_idx, lo_idx, i, side, zone_lo, zone_hi):
    """Evaluate a candidate entry zone against the leg's retracement.

    Returns a dict with the leg, its levels, and a verdict. Never raises: a
    filter that crashes is worse than one that abstains, because the scan would
    silently produce zero setups and look like a quiet market.
    """
    try:
        leg = impulse_leg(H, L, hi_idx, lo_idx, i, side)
        if not leg:
            return dict(ok=None, kind="tanpa_leg", detail="tidak ada leg impulsif yang jelas")
        origin, terminus, bars = leg
        lv = levels(origin, terminus, side)
        ov = overlap_ratio(zone_lo, zone_hi, origin, terminus, side)
        if not ov:
            return dict(ok=None, kind="tanpa_leg", detail="leg tidak terukur")
        near, far = ov
        kind = classify(near, far)
        return dict(ok=(kind in ("golden", "sweet_spot", "sebagian_golden")),
                    kind=kind, near=round(near, 3), far=round(far, 3),
                    origin=origin, terminus=terminus, leg_bars=bars,
                    levels={str(p): lv[p] for p in LEVELS},
                    detail="zona entri %.2f-%.2f dari leg %d bar" % (near, far, bars))
    except Exception as e:
        return dict(ok=None, kind="galat", detail=str(e)[:60])


def detect_choch(C, H, L, hi_idx, lo_idx, i, bos):
    """Distinguish CHoCH from BOS.

    CHoCH = the break goes AGAINST the prior structure (first sign of reversal).
    BOS   = the break continues the prior structure.

    Prior structure is read from where price closed relative to the previous
    swing range, not from the EMA bias -- EMA is a lagging average and would
    label almost everything a continuation.
    """
    if not bos:
        return ""
    try:
        ph = [j for j in hi_idx if j < i]
        pl = [j for j in lo_idx if j < i]
        if len(ph) < 2 or len(pl) < 2:
            return "BOS"
        prior_high = max(H[j] for j in ph[-3:-1]) if len(ph) >= 3 else H[ph[-2]]
        prior_low = min(L[j] for j in pl[-3:-1]) if len(pl) >= 3 else L[pl[-2]]
        mid = (prior_high + prior_low) / 2.0
        prev_close = C[i - 1]
        if bos == "BULL":
            return "CHoCH" if prev_close < mid else "BOS"
        return "CHoCH" if prev_close > mid else "BOS"
    except Exception:
        return "BOS"


def breaks(C, H, L, hi_idx, lo_idx, lookback=150):
    """Ordered list of structure breaks: [(bar_index, 'BULL'|'BEAR'), ...].

    The scanner only flags a break on the single bar where close crosses the
    last pivot. But the entry ranges that matter are the ones printed AFTER the
    break, while price retraces -- exactly the bars where that flag is empty.
    So the break has to be remembered for a while, not sampled per bar.

    A pivot only counts as a breakable level once it is old enough to be a real
    swing (>= 2 bars back), otherwise the same bar that made the high breaks it.
    """
    n = len(C)
    start = max(5, n - lookback)
    out = []
    for i in range(start, n):
        ph = [j for j in hi_idx if j <= i - 2]
        pl = [j for j in lo_idx if j <= i - 2]
        if not ph or not pl:
            continue
        rH = H[ph[-1]]
        rL = L[pl[-1]]
        if C[i] > rH and C[i - 1] <= rH:
            out.append((i, "BULL"))
        elif C[i] < rL and C[i - 1] >= rL:
            out.append((i, "BEAR"))
    return out


def structure_state(C, H, L, hi_idx, lo_idx, lookback=150):
    """Most recent break plus its label.

    BOS   = the latest break continues the previous break's direction.
    CHoCH = the latest break goes against it (first sign of a reversal).

    Returns dict(side, bars_ago, label, prev_side) or None when price has not
    broken anything inside the lookback window.
    """
    bs = breaks(C, H, L, hi_idx, lo_idx, lookback)
    if not bs:
        return None
    i_last, side = bs[-1]
    prev = bs[-2][1] if len(bs) >= 2 else ""
    label = "BOS" if (not prev or prev == side) else "CHoCH"
    return dict(side=side, bars_ago=len(C) - 1 - i_last, label=label,
                prev_side=prev, bar=i_last)
