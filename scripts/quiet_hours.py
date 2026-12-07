#!/usr/bin/env python3
"""Quiet hours: 23:00-07:00 WIB. No new signals, no new positions.

Deliberately a single shared module instead of a constant pasted into each
script. The rule must hold everywhere at once -- a gate in the scanner alone
would still let a stale feed be opened by the paper-trading tick, and a gate in
the tick alone would still publish signals that the ledger then refuses to
honour. Three call sites, one definition, one place to change the window.

What is NOT blocked: settling, marking to market, and closing open positions.
A position opened at 22:00 must still be allowed to hit its stop at 03:00 --
blocking settlement during the quiet window would silently freeze risk at the
one hour nobody is watching.
"""
import datetime

WIB = datetime.timezone(datetime.timedelta(hours=7))

BLACKOUT_START = 23      # 23:00 WIB inclusive
BLACKOUT_END = 7         # 07:00 WIB exclusive


def now_wib():
    return datetime.datetime.now(WIB)


def is_blackout(dt=None):
    """True when the clock sits inside the quiet window (wraps midnight)."""
    dt = dt or now_wib()
    h = dt.astimezone(WIB).hour
    if BLACKOUT_START > BLACKOUT_END:      # window crosses midnight
        return h >= BLACKOUT_START or h < BLACKOUT_END
    return BLACKOUT_START <= h < BLACKOUT_END


def label():
    return "%02d:00-%02d:00 WIB" % (BLACKOUT_START, BLACKOUT_END)


def note(dt=None):
    """Short human line explaining why nothing is happening."""
    dt = dt or now_wib()
    return ("Jeda malam %s — tidak ada sinyal atau posisi baru. "
            "Posisi terbuka tetap dipantau dan tetap bisa kena SL/TP."
            % label())


if __name__ == "__main__":
    n = now_wib()
    print("sekarang %s WIB (%s)" % (n.strftime("%H:%M"), n.strftime("%d-%m-%Y")))
    print("jam tenang %s" % label())
    print("blackout:", is_blackout())
