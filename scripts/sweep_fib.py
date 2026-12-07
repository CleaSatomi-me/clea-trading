#!/usr/bin/env python3
"""Measure the Fibonacci filter BEFORE making it block anything.

Two scans in this project already died to a filter that rejected 100% of
candidates (the 65-ATR unit mix, and rr<1.2 after TP1 moved to 1.0R). Both
looked correct in review and were only visible in the rejection census. So this
sweep reports the partition first and the code decides second.

Output: for every pair that reaches build_signal, which retracement band its
entry zone occupies, plus the pass rate. If one band swallows everything, the
band boundaries are wrong, not the market.
"""
import json
import os
import sys

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import fib  # noqa: E402
import hourly_signal_scan_v3 as scan  # noqa: E402


def main():
    # the scanner builds its universe inside main(), so reuse the cached klines
    # already sitting on disk -- no second CoinGecko round trip.
    cache = {}
    try:
        cache = json.load(open(os.path.expanduser(
            "~/.hermes/cache/scratch/klines_cache.json")))
    except Exception:
        pass
    syms = list(cache.keys())

    rows = []
    for s in syms:
        d = cache.get(s)
        if d and isinstance(d, list) and d and isinstance(d[0], dict):
            d = [[r['t'], r['o'], r['h'], r['l'], r['c'], r['v'], 0] for r in d]
        if not d:
            d = scan.candles(s, '1h')
        if not d or len(d) < 80:
            continue
        a, why = scan.analyze(s, d)
        if not a:
            continue
        H = [float(r[2]) for r in d]
        L = [float(r[3]) for r in d]
        C = [float(r[4]) for r in d]
        hi, lo = scan.pivots(H, L)
        b = scan.build_signal(a, d)
        if not b:
            continue
        choch = fib.detect_choch(C, H, L, hi, lo, len(C) - 1, a['bos'])
        v = fib.check(H, L, hi, lo, len(C) - 1, a['bias'],
                      b['entry_lo'], b['entry_hi'])
        rows.append((s, a['bias'], a['bos'], choch, v))

    if not rows:
        print("tidak ada kandidat")
        return

    print("kandidat yang mencapai build_signal: %d" % len(rows))
    from collections import Counter
    kinds = Counter(r[4]['kind'] for r in rows)
    for k, n in kinds.most_common():
        pct = 100.0 * n / len(rows)
        print("  %-16s %3d  %5.1f%%  %s" %
              (k, n, pct, "LOLOS" if k in ("golden", "sweet_spot", "sebagian_golden") else "tolak"))
    passed = sum(n for k, n in kinds.items()
                 if k in ("golden", "sweet_spot", "sebagian_golden"))
    print("lolos fib: %d dari %d (%.0f%%)" % (passed, len(rows), 100.0 * passed / len(rows)))

    print("\nlabel struktur:")
    for k, n in Counter(r[3] for r in rows).most_common():
        print("  %-8s %d" % (k or "-", n))

    print("\ncontoh:")
    for s, bias, bos, choch, v in rows[:10]:
        print("  %-12s %-4s %-5s %-5s %-16s %s" % (
            s, bias, bos or "-", choch or "-", v['kind'], v.get('detail', '')))


if __name__ == "__main__":
    main()
