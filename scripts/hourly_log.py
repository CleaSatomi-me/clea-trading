#!/usr/bin/env python3
"""Append one entry per hour to the public dashboard log.

The signal scanner runs at :00 and writes its feed to disk. This script turns
that hour into a single row the dashboard can render: how many pairs were read,
how many setups survived each book, and where equity stood.

Why a file instead of live API calls from the page: the browser cannot reach
BingX (no CORS header) and an hourly history is not something the exchange
hands over anyway. So the machine records it, and the page reads a colocated
JSON on the same origin.

Idempotent per hour: re-running inside the same hour replaces that hour's row
instead of appending a duplicate -- the publish job may fire more than once
after a retry.

Usage: hourly_log.py            (writes ~/.hermes/cache/paper/hourly.json)
"""
import json
import os
import sys
import datetime

import quiet_hours

CACHE = os.path.expanduser("~/.hermes/cache/paper")
LEDGER = os.path.join(CACHE, "ledger.json")
OUT = os.path.join(CACHE, "hourly.json")
FEED_V2 = os.path.expanduser("~/.hermes/cache/charts/signals_latest.json")
FEED_V3 = os.path.expanduser("~/.hermes/cache/charts/signals_v3.json")
WIB = datetime.timezone(datetime.timedelta(hours=7))
KEEP = 240          # ten days of hours; older rows fall off the tail


def load(path, default=None):
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return default


def n_signals(path):
    d = load(path, {}) or {}
    return len(d.get("signals") or []), d.get("n_pairs") or 0


def main():
    now = datetime.datetime.now(WIB)
    # The row belongs to the hour that just closed, so a job that fires at
    # :20 attributes the :00 scan to :00 -- not to :20.
    slot = now.replace(minute=0, second=0, microsecond=0)

    led = load(LEDGER, {}) or {}
    open_pos = led.get("open") or []
    equity = led.get("equity") or 0.0
    start = led.get("equity_start") or 10000.0

    n2, pairs = n_signals(FEED_V2)
    n3, _ = n_signals(FEED_V3)

    # During quiet hours the scanner is deliberately silent, so the feed holds
    # zero pairs and zero signals. Recording that as "0 pairs scanned" reads
    # like a broken scanner; flag the hour so the page can say "paused" instead
    # of pretending a scan happened. Equity still moves -- settlement keeps
    # running -- so those columns stay real either way.
    # Two conditions, not one: the clock AND an actually empty feed. Before the
    # rule was deployed the 23:00-07:00 scans still ran normally, so flagging a
    # night hour that produced 120 pairs would label a real scan as "paused".
    quiet = bool(quiet_hours.is_blackout(slot) and not pairs and not n2 and not n3)

    rows = load(OUT, []) or []
    if not isinstance(rows, list):
        rows = []

    prev = None
    for r in rows:
        if r.get("hour") != slot.strftime("%Y-%m-%d %H:00"):
            prev = r
            break

    entry = {
        "hour": slot.strftime("%Y-%m-%d %H:00"),
        "wib": slot.strftime("%d-%m %H:%M"),
        "ts": int(slot.timestamp()),
        "pairs": pairs,
        "sig_v2": n2,
        "sig_v3": n3,
        "open": len(open_pos),
        "equity": round(equity, 2),
        "ret_pct": round((equity / start - 1) * 100, 2) if start else 0.0,
        "d_equity": round(equity - (prev.get("equity") or 0), 2) if prev else 0.0,
        "quiet": bool(quiet),
    }

    rows = [r for r in rows if r.get("hour") != entry["hour"]]
    rows.append(entry)
    rows.sort(key=lambda r: r.get("ts") or 0, reverse=True)
    rows = rows[:KEEP]

    tmp = OUT + ".tmp"
    with open(tmp, "w") as f:
        json.dump(rows, f, indent=1, ensure_ascii=False)
    os.replace(tmp, OUT)

    tag = " QUIET" if quiet else ""
    print("%s pairs=%d v2=%d v3=%d open=%d equity=%.2f%s"
          % (entry["wib"], entry["pairs"], entry["sig_v2"],
             entry["sig_v3"], entry["open"], entry["equity"], tag))


if __name__ == "__main__":
    main()
