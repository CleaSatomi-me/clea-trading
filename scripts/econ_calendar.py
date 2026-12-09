#!/usr/bin/env python3
"""Macro/economic calendar feed for the dashboard ticker.

Pulls the ForexFactory weekly calendar (no key, no login) and keeps only what a
1H crypto trader actually needs to know about: events still ahead of us, with a
countdown. Cached to JSON so the dashboard never blocks on a network call.

Design notes
------------
* Time is converted to WIB at parse time and stored as an epoch. The dashboard
  is read in Jakarta; storing the source timezone and converting in the browser
  would put that join in two places and invite drift on the DST weeks.
* High-impact events always make the cut. Low/medium only when nothing high is
  close, otherwise the ticker buries the one line that matters under twelve
  lines that do not.
* Stale-cache fallback is deliberate: an expired calendar is still better than
  an empty ticker, but it must say so, so the reader knows to discount it.
"""
import json
import os
import sys
import time
import urllib.request
from datetime import datetime, timedelta, timezone

WIB = timezone(timedelta(hours=7))
SRC = "https://nfs.faireconomy.media/ff_calendar_thisweek.json"
CACHE = "/home/hermes/.hermes/cache/charts/econ_events.json"
META = "/home/hermes/.hermes/cache/charts/econ_events_meta.json"

IMPACT_WEIGHT = {"High": 3, "Medium": 2, "Low": 1, "Holiday": 0}


def fetch(url, timeout=20):
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (clea-dashboard)"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8", "replace"))


def build(raw, now=None):
    now = now or datetime.now(WIB)
    out = []
    for e in raw:
        try:
            dt = datetime.fromisoformat(e["date"])
        except (KeyError, ValueError):
            continue
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=WIB)
        dt = dt.astimezone(WIB)
        if dt < now:
            continue
        out.append({
            "ts": int(dt.timestamp()),
            "wib": dt.strftime("%d %b %H:%M"),
            "day": dt.strftime("%a"),
            "country": (e.get("country") or "").upper(),
            "title": (e.get("title") or "").strip(),
            "impact": e.get("impact") or "Low",
            "forecast": (e.get("forecast") or "").strip(),
            "previous": (e.get("previous") or "").strip(),
        })
    out.sort(key=lambda x: (x["ts"], -IMPACT_WEIGHT.get(x["impact"], 0)))
    return out


def pick(events, horizon_h=72, limit=14):
    """High impact first, nearest first; fall back to lighter events only to fill."""
    hi = [e for e in events if e["impact"] == "High" and e["ts"] <= now_horizon(events, horizon_h)]
    rest = [e for e in events if e["impact"] != "High" and e["impact"] != "Holiday"]
    chosen = hi[:limit]
    if len(chosen) < limit:
        seen = {e["ts"] for e in chosen}
        for e in rest:
            if len(chosen) >= limit:
                break
            if e["ts"] in seen:
                continue
            chosen.append(e)
    # Trim anything absurdly far out; a ticker line about next month is noise.
    chosen = [e for e in chosen if e["ts"] - int(time.time()) <= horizon_h * 3600]
    chosen.sort(key=lambda x: x["ts"])
    return chosen


def now_horizon(events, horizon_h):
    return int(time.time()) + horizon_h * 3600


def main():
    now = datetime.now(WIB)
    try:
        raw = fetch(SRC)
    except Exception as exc:  # noqa: BLE001 - network can fail in many ways
        print("fetch failed: %s" % exc, file=sys.stderr)
        if os.path.exists(CACHE):
            print("keeping previous cache", file=sys.stderr)
            return 0
        return 1

    events = build(raw, now)
    chosen = pick(events, horizon_h=96, limit=14)

    os.makedirs(os.path.dirname(CACHE), exist_ok=True)
    with open(CACHE, "w") as f:
        json.dump(chosen, f, indent=1)
    with open(META, "w") as f:
        json.dump({
            "fetched_at": int(time.time()),
            "fetched_wib": now.strftime("%d-%m-%Y %H:%M WIB"),
            "total_seen": len(events),
            "picked": len(chosen),
            "high": sum(1 for e in chosen if e["impact"] == "High"),
        }, f, indent=1)

    print("econ: %d picked of %d upcoming (high=%d)" % (
        len(chosen), len(events), sum(1 for e in chosen if e["impact"] == "High")))
    for e in chosen[:5]:
        print("  %s %-4s %-6s %s" % (e["wib"], e["impact"], e["country"], e["title"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
