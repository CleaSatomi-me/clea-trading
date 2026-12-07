#!/usr/bin/env python3
"""Backfill MFE/MAE onto closed positions from cached klines.

MFE (max favourable excursion) answers the question the post-mortem kept
guessing at: "was the target too far?" If a trade reached 1.7R but its TP1 sat
at 1.9R, that is a geometry miss. If it never passed 0.3R, the target distance
was irrelevant and the thesis was simply wrong.

Run once after adding the field; new closes record it during settle().
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import paper_trade as pt  # noqa: E402

KL = os.path.expanduser("~/.hermes/cache/scratch/klines_cache.json")


def main():
    d = pt.load()
    try:
        kl = json.load(open(KL))
    except Exception:
        kl = {}

    n = miss = 0
    for p in d["closed"]:
        if p.get("mfe_r") is not None:
            continue
        rows = kl.get(p["symbol"])
        if not rows:
            miss += 1
            continue
        e = float(p["entry"])
        risk = abs(float(p.get("sl_initial") or p["sl"]) - e) or 1e-12
        short = p["side"] == "short"
        after = [r for r in rows if r["t"] > p["opened_at"]][:220]
        if not after:
            miss += 1
            continue
        sl0 = float(p.get("sl_initial") or p["sl"])
        mfe = mae = 0.0
        for r in after:
            fav = ((e - r["l"]) if short else (r["h"] - e)) / risk
            adv = ((r["h"] - e) if short else (e - r["l"])) / risk
            mfe = max(mfe, fav)
            mae = max(mae, adv)
            # STOP AT THE STOP. Measuring excursion past the exit is the single
            # easiest way to manufacture an edge that does not exist: a trade
            # that died on bar 1 and rallied to 4R three days later did not
            # "come close to target" -- it was already closed.
            if (r["h"] >= sl0) if short else (r["l"] <= sl0):
                break
        p["mfe_r"] = round(mfe, 2)
        p["mae_r"] = round(mae, 2)
        n += 1

    pt.save(d)
    print("backfill MFE: %d | tanpa kline: %d" % (n, miss))


if __name__ == "__main__":
    main()
