#!/usr/bin/env python3
"""Run the v2/v3 scanner against a throwaway feed path (no ledger impact).

The scanners hardcode PUB_PATH at import time, so a plain run would overwrite
live signals_latest.json and let the paper tick act on a test hour. This harness
imports the module, redirects PUB_PATH to a scratch file, runs main(), and
prints what the chop guard did.
"""
import json
import os
import sys
import io
import contextlib

sys.path.insert(0, "/home/hermes/.hermes/scripts")

MOD = sys.argv[1] if len(sys.argv) > 1 else "hourly_signal_scan_v2"
OUT = "/home/hermes/.hermes/cache/scratch/dry_%s.json" % MOD

m = __import__(MOD)
m.PUB_PATH = OUT
m.PUB_DIR = os.path.dirname(OUT)

# Quiet hours would short-circuit main() at 00:xx WIB and never reach the guard.
# Disable only the pause switch, so the run exercises the real signal path.
if os.environ.get("DRY_IGNORE_QUIET") == "1":
    m.quiet_hours.is_blackout = lambda now: False
    m.quiet_hours.event_blackout = lambda now: None


# Force a chop verdict to prove the gate is wired, not merely imported.
if os.environ.get("DRY_FORCE_CHOP") == "1":
    _real = m.chop_guard.market_state
    m.chop_guard.market_state = lambda *a, **k: dict(rng_atr=0.42, eff6=0.88,
                                                     atr_pct=0.9, chop=True,
                                                     reasons=["forced thin bar"],
                                                     at=0, bar_t=0)


# v3's own filters can yield zero candidates, which would leave the chop gate
# untested on that path. Inject one synthetic SHORT so the gate itself is what
# gets exercised.
if os.environ.get("DRY_INJECT_CAND") == "1":
    _orig_build = m.build_signal
    def _padded(a, d1h, *args, **kw):
        b = _orig_build(a, d1h, *args, **kw)
        if b:
            return b
        px = float(a.get("price") or 100.0)
        return dict(sym=a.get("sym", "TEST"), side="BEAR", price=px,
                    entry_lo=px * 1.001, entry_hi=px * 1.005, sl=px * 1.01,
                    tp=[px * 0.99, px * 0.98, px * 0.97], rr=2.0, stop_atr=1.0,
                    fee_r=0.1, bind="uji", tp_basis="uji", note="uji chop gate",
                    fill_px=px, zone_width_atr=0.2, score=9)
    m.build_signal = _padded

buf = io.StringIO()
with contextlib.redirect_stdout(buf):
    m.main()

txt = buf.getvalue()
print("=== stdout tail ===")
print(txt[-1200:])

if os.path.exists(OUT):
    d = json.load(open(OUT))
    print("\n=== published ===")
    print("n_candidates:", d.get("n_candidates"), "signals:", len(d.get("signals") or []))
    rej = d.get("rejection") or {}
    for k in sorted(rej):
        if "chop" in k:
            print("  ", k, "=", rej[k])
    print("sides:", [s.get("side") for s in (d.get("signals") or [])])
    print("--- rejection census:")
    for k, v in sorted(rej.items(), key=lambda x: -x[1] if isinstance(x[1], int) else 0)[:12]:
        print("  %-28s %s" % (k, v))
else:
    print("no output file")
