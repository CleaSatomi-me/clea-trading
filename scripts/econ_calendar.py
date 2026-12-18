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


def fetch(url, timeout=20, attempts=3):
    """GET and decode the calendar JSON, retrying the CDN's rate limit.

    faireconomy answers 429 when this box and a manual curl overlap; a single
    attempt would then take the whole ticker down for an hour. Backoff is
    short because the cron slot is hourly and the page degrades gracefully.
    """
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0 (clea-dashboard)"})
    last = None
    for i in range(attempts):
        try:
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return json.loads(r.read().decode("utf-8", "replace"))
        except Exception as exc:  # noqa: BLE001 - 429/5xx/timeout share a path
            last = exc
            time.sleep(2 + 3 * i)
    raise last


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
        out.append({
            # Release time is kept for past events too: pick() needs them as
            # the weekend backfill, and dropping them here was what emptied
            # the calendar every Friday night.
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


# Never hand the ticker a list so short it reads as broken. Below this many
# upcoming events, the most recent prints are shown as context (the dashboard
# already styles them "sudah rilis").
MIN_ROWS = 5
BACKFILL_H = 30          # how far back a released event may sit and still count


def pick(events, horizon_h=96, limit=14, now_ts=None):
    """Upcoming first (high impact, then the rest), backfilled with what just printed.

    The weekly file ends Friday 10:00 New York (22:00 WIB). From then until the
    next week rolls over -- about 50 hours -- every event is in the past, the
    upcoming-only filter returned [], build_ticker() saw an empty list and
    rendered nothing: the macro calendar silently vanished on Friday night.
    Released events are context, never preferred over something still ahead.
    """
    now_ts = int(now_ts if now_ts is not None else time.time())
    ahead = [e for e in events if e["ts"] > now_ts
             and e["ts"] <= now_ts + horizon_h * 3600]
    chosen, seen = [], set()
    for e in ahead:
        if len(chosen) >= limit or e["impact"] != "High":
            continue
        chosen.append(e)
        seen.add(e["ts"])
    for e in ahead:
        if len(chosen) >= limit:
            break
        if e["ts"] in seen or e["impact"] == "Holiday":
            continue
        chosen.append(e)
        seen.add(e["ts"])
    if len(chosen) < MIN_ROWS:
        back = [e for e in events if e["ts"] <= now_ts
                and e["ts"] >= now_ts - BACKFILL_H * 3600 and e["impact"] != "Holiday"]
        back.sort(key=lambda e: -e["ts"])
        for e in back:
            if len(chosen) >= limit:
                break
            if e["ts"] in seen:
                continue
            chosen.append(dict(e, released=True))
            seen.add(e["ts"])
    # Upcoming first, then what already printed (most recent release first).
    # A calendar that opens on yesterday's numbers buries the countdown the
    # ticker exists for.
    chosen.sort(key=lambda x: (x["ts"] <= now_ts, -x["ts"] if x["ts"] <= now_ts else x["ts"]))
    return chosen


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

    # An empty result is a signal about the SOURCE (a holiday week, a truncated
    # file), not permission to erase a calendar that still holds next week's
    # releases. Keep the previous cache and say so on stderr.
    if not chosen and os.path.exists(CACHE):
        try:
            prev = json.load(open(CACHE))
        except Exception:  # noqa: BLE001
            prev = []
        if len(prev) > MIN_ROWS:
            print("econ: no upcoming events in the feed; keeping %d cached"
                  % len(prev), file=sys.stderr)
            return 0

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

    print("econ: %d picked of %d seen (high=%d, backfilled=%d)" % (
        len(chosen), len(events), sum(1 for e in chosen if e["impact"] == "High"),
        sum(1 for e in chosen if e.get("released"))))
    for e in chosen[:5]:
        print("  %s %-4s %-6s %s" % (e["wib"], e["impact"], e["country"], e["title"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
