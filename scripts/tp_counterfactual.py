#!/usr/bin/env python3
"""Counterfactual: what would the ledger look like if TP geometry followed the
post-mortem finding ("target too far") instead of a fixed structural ladder?

Same entries, same stops, same direction, same 40/30/30 legs. The ONLY thing
that changes is the distance of the target ladder from entry, scaled by k.
That isolates one variable, which is the whole point -- a redesign that changes
entry, stop and target at once can never be attributed to anything.

Conservative intrabar rule: if a bar touches both the stop and a target, the
stop is assumed first. That understates every variant equally, so the
comparison stays fair, and it never flatters a wider target.

Nothing here is a live change. It answers: is the diagnosis worth acting on?
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import paper_trade as pt  # noqa: E402

CACHE = os.path.expanduser("~/.hermes/cache/paper")
KL = os.path.expanduser("~/.hermes/cache/scratch/klines_cache.json")
FEE_R = 0.06
LEGS = (0.40, 0.30, 0.30)


def paths(trades):
    """Fetch each symbol's klines once; cache to disk so re-runs cost nothing."""
    cache = {}
    if os.path.exists(KL):
        try:
            cache = json.load(open(KL))
        except Exception:
            cache = {}
    out = {}
    for p in trades:
        s = p["symbol"]
        if s in out:
            continue
        rows = cache.get(s)
        if not rows:
            try:
                rows = pt.fetch_klines(s, p.get("interval", "1h"), 500)
            except Exception:
                rows = []
            cache[s] = rows
        out[s] = rows
    try:
        json.dump(cache, open(KL, "w"))
    except Exception:
        pass
    return out


def simulate(p, rows, k=1.0, tp_fixed_r=None):
    """Return R for one trade with the ladder scaled by k (or TP1 pinned at tp_fixed_r)."""
    e = float(p["entry"])
    sl0 = float(p.get("sl_initial") or p["sl"])
    risk = abs(sl0 - e) or 1e-12
    short = p["side"] == "short"
    tps = [float(x) for x in (p.get("tp") or [])][:3]
    if len(tps) < 3:
        return None

    def px(r, v):
        return (e - v * risk) if short else (e + v * risk)

    # ladder in R units, then scaled
    tp_r = [abs(t - e) / risk for t in tps]
    if tp_fixed_r:
        tp_r[0] = tp_fixed_r
        # keep the original spacing between rungs, shifted by the TP1 change
        shift = tp_fixed_r - abs(tps[0] - e) / risk
        for i in (1, 2):
            tp_r[i] = max(tp_r[i] + shift, tp_fixed_r + 0.3 * i)
    tp_r = [max(v * k, 0.05) if not tp_fixed_r else v for v in tp_r]
    tp_r.sort()

    after = [r for r in rows if r["t"] > p["opened_at"]][:220]
    if not after:
        return None

    stop_r = 1.0          # current stop, in R from entry
    stop_px = sl0         # and the price it sits at; TP1 moves this to entry
    legs = list(LEGS)
    filled = [False, False, False]
    realized = 0.0

    for r in after:
        # stop first: conservative
        hit_sl = (r["h"] >= stop_px) if short else (r["l"] <= stop_px)
        if hit_sl:
            for i, w in enumerate(legs):
                if not filled[i] and w > 0:
                    realized += w * (-stop_r)
                    legs[i] = 0.0
            return realized - FEE_R

        best = ((e - r["l"]) if short else (r["h"] - e)) / risk
        for i in range(3):
            if filled[i]:
                continue
            # Every rung this bar reached fills IN THIS BAR. The old `break`
            # filled one leg per bar and then valued the rest at the bar's
            # close — a single 15R candle was booked as "TP1 plus 60% at 14.8R",
            # which is where the harness's +12.8R drift over the real ledger
            # came from. It was measuring intrabar luck, not the target ladder.
            if best >= tp_r[i]:
                realized += legs[i] * tp_r[i]
                legs[i] = 0.0
                filled[i] = True
                if i == 0:
                    stop_r = 0.0      # TP1 -> stop to break-even, as the ledger does
                    stop_px = e

    # ran out of bars: mark to last close
    last = ((e - after[-1]["c"]) if short else (after[-1]["c"] - e)) / risk
    for i, w in enumerate(legs):
        if not filled[i] and w > 0:
            realized += w * last
            legs[i] = 0.0
    return realized - FEE_R


def main():
    d = pt.load()
    trades = [p for p in d.get("closed", []) if p.get("source") == "v2"]
    trades.sort(key=lambda p: p.get("opened_at") or 0)
    kls = paths(trades)
    print("trade v2: %d | simbol: %d" % (len(trades), len(kls)))

    variants = [("k=1.00 (sekarang)", dict(k=1.0)),
                ("k=0.90", dict(k=0.90)),
                ("k=0.80", dict(k=0.80)),
                ("k=0.70", dict(k=0.70)),
                ("k=0.60", dict(k=0.60))]
    for r in (1.0, 1.2, 1.5, 2.0, 2.5):
        variants.append(("TP1=%0.1fR" % r, dict(tp_fixed_r=r)))

    base = None
    print("\n%-18s %8s %8s %8s %8s" % ("varian", "total", "rata", "win%", "R/atr"))
    for name, kw in variants:
        rs = []
        for p in trades:
            rows = kls.get(p["symbol"]) or []
            v = simulate(p, rows, **kw)
            if v is not None:
                rs.append(v)
        if not rs:
            continue
        tot = sum(rs)
        win = 100.0 * sum(1 for x in rs if x > 0) / len(rs)
        print("%-18s %+8.2f %+8.3f %7.0f%%" % (name, tot, tot / len(rs), win))
        if base is None:
            base = tot

    # sanity: does the simulator reproduce the real ledger at k=1.0?
    real = sum(p.get("pnl_r", 0) for p in trades)
    print("\nkontrol: ledger nyata %+.2fR vs simulator k=1.0 %+.2fR" % (real, base))


if __name__ == "__main__":
    main()
