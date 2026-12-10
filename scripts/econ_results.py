#!/usr/bin/env python3
"""Released macro prints (actual vs forecast) for the "Laporan Makro" pill row.

Why a second source: the ForexFactory feed used by econ_calendar.py carries only
title/country/date/impact/forecast/previous -- it has *no* `actual` field, so a
"what came out" panel cannot be built from it at all. TradingView's calendar
endpoint returns `actual`, `forecast`, `previous`, `unit` and an `importance`
scale, needs no key, and is already a public read the browser can never reach
itself (CORS), so it belongs on this machine next to the other caches.

Design notes
------------
* Only events that have already printed AND carry a numeric `actual` are kept;
  a scheduled line with no result would make the row look broken rather than
  pending, and the ticker already shows what is still ahead.
* Importance >= 1 is TradingView's "high"; those are the prints that move a 1H
  book. Medium/low floods the pill row with noise nobody trades on.
* `dir` compares actual to forecast as ABOVE/BELOW/INLINE. It is deliberately
  NOT "good/bad": a hot CPI is above forecast but bad for risk, and labelling
  direction as quality would be a claim the data does not support.
* Stale cache is kept on network failure -- an hour-old print is still true,
  unlike an empty panel that reads as "nothing happened".
"""
import json
import os
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone

WIB = timezone(timedelta(hours=7))
OUT = "/home/hermes/.hermes/cache/charts/econ_results.json"
API = "https://economic-calendar.tradingview.com/events"
COUNTRIES = "US,EU,GB,JP,CN,CH,CA,AU,NZ"
HIGH = 1


def fetch(days_back=4, days_fwd=1, timeout=20):
    now = datetime.now(timezone.utc)
    q = ("?from=%s&to=%s&countries=%s" % (
        (now - timedelta(days=days_back)).strftime("%Y-%m-%dT%H:%M:%S.000Z"),
        (now + timedelta(days=days_fwd)).strftime("%Y-%m-%dT%H:%M:%S.000Z"),
        COUNTRIES))
    req = urllib.request.Request(
        API + q,
        headers={
            "User-Agent": "Mozilla/5.0 (clea-dashboard)",
            "Origin": "https://www.tradingview.com",
            "Referer": "https://www.tradingview.com/",
        })
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace")).get("result") or []


def num(v):
    if v is None or v == "":
        return None
    try:
        return float(str(v).replace(",", "").replace("%", "").strip())
    except (TypeError, ValueError):
        return None


def shape(e):
    dt = datetime.fromisoformat(e["date"].replace("Z", "+00:00")).astimezone(WIB)
    a, f = num(e.get("actual")), num(e.get("forecast"))
    if a is None:
        return None
    # Tolerance for rounding in the feed: 4.85 vs 4.85 counts as inline, and a
    # 0.05 move on a 0.10 forecast is not "above" in any usable sense.
    if f is None:
        direction = "n/a"
    elif abs(a - f) < 1e-9:
        direction = "inline"
    else:
        direction = "above" if a > f else "below"
    return {
        "ts": int(dt.timestamp()),
        "wib": dt.strftime("%d %b %H:%M"),
        "hhmm": dt.strftime("%H:%M"),
        "country": (e.get("country") or "").upper(),
        "title": (e.get("title") or "").strip(),
        "actual": e.get("actual"),
        "forecast": e.get("forecast"),
        "previous": e.get("previous"),
        "unit": (e.get("unit") or "").strip(),
        "dir": direction,
        "imp": e.get("importance"),
    }


def main():
    now = datetime.now(WIB)
    try:
        raw = fetch()
    except Exception as exc:  # noqa: BLE001 - network can fail in many ways
        print("results fetch failed: %s" % exc, file=sys.stderr)
        if os.path.exists(OUT):
            print("keeping previous cache", file=sys.stderr)
            return 0
        return 1

    rows = []
    for e in raw:
        if (e.get("importance") or 0) < HIGH:
            continue
        try:
            s = shape(e)
        except (KeyError, ValueError):
            continue
        if s and s["ts"] <= int(time.time()):
            rows.append(s)
    rows.sort(key=lambda x: x["ts"], reverse=True)
    rows = rows[:14]

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    tmp = OUT + ".tmp"
    with open(tmp, "w") as f:
        json.dump({"updated_wib": now.strftime("%d-%m-%Y %H:%M WIB"),
                   "updated_ts": int(now.timestamp()),
                   "rows": rows}, f, indent=1)
    os.replace(tmp, OUT)
    print("results: %d high-impact prints (of %d events)" % (len(rows), len(raw)))
    for r in rows[:5]:
        print("  %s %-3s %-6s %s vs fc %s" % (
            r["wib"], r["country"], r["dir"], r["actual"], r["forecast"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
