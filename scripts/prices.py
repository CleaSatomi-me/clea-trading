#!/usr/bin/env python3
"""Live mark prices for open paper positions, written as same-origin JSON.

Why a file and not a direct browser fetch: BingX does not send an
Access-Control-Allow-Origin header, so a page on github.io cannot call
open-api.bingx.com (verified: fetch fails with "Failed to fetch"). Gate.io does
send `*`, but it is a different exchange and its price is not the book this
ledger fills against -- substituting it would silently corrupt every number on
the page.

So the prices come from BingX on this machine, get written next to the HTML,
and the page polls that colocated file. Same origin, no CORS, no third party,
and the source stays the venue the ledger actually trades.

Usage: prices.py            (writes ~/.hermes/cache/paper/prices.json)
"""
import json
import os
import sys
import time
import urllib.request
import datetime

CACHE = os.path.expanduser("~/.hermes/cache/paper")
LEDGER = os.path.join(CACHE, "ledger.json")
OUT = os.path.join(CACHE, "prices.json")
API = "https://open-api.bingx.com/openApi/swap/v2/quote/price"
WIB = datetime.timezone(datetime.timedelta(hours=7))
UA = {"User-Agent": "Mozilla/5.0"}


def fetch_price(sym, timeout=12):
    url = "%s?symbol=%s" % (API, sym)
    req = urllib.request.Request(url, headers=UA)
    d = json.load(urllib.request.urlopen(req, timeout=timeout))
    if d.get("code") != 0:
        raise RuntimeError(d.get("msg") or "api error")
    return float(d["data"]["price"])


def main():
    try:
        led = json.load(open(LEDGER))
    except Exception as e:
        sys.exit("ledger tidak terbaca: %s" % e)

    opens = led.get("open") or []
    out = {"updated": datetime.datetime.now(WIB).strftime("%d-%m-%Y %H:%M:%S"),
           "source": "BingX swap quote/price", "prices": {}, "failed": []}

    # Equity parts for the live number on the dashboard.
    #
    # The previous formula was `live = eq_base + usd_open_total - usd_open_base`,
    # which is wrong: `eq_base` (ledger.equity) ALREADY contains unrealized marks
    # as of the last hourly build, so adding today's running total and subtracting
    # only the marks frozen at that build double-counted every gain made since.
    # It drifted worse with every 5-minute refresh (16.278,58 -> 19.433 -> 21.068
    # on 11 Des). Equity is only ever `start + realized + unrealized`; there is no
    # need to reverse-engineer it from a stored snapshot.
    #
    # `eq_realized` is the honest base: all closed trade P/L, independent of any
    # build. `usd_open_base` is kept only as the marks total in the ledger right
    # now (== `usd_open_total` at the instant of build) so old pages still render.
    realized = sum(float(t.get("pnl_usd") or 0) for t in (led.get("closed") or []))
    out["eq_start"] = round(float(led.get("equity_start") or 10000.0), 2)
    out["eq_realized"] = round(realized, 2)
    out["eq_base"] = round(float(led.get("equity") or 0), 2)
    out["usd_open_base"] = round(sum(
        sum(m.get("net_usd", 0) for m in p.get("marks", [])) for p in opens), 2)
    out["usd_open_total"] = 0.0

    for p in opens:
        sym = p.get("symbol")
        if not sym:
            continue
        try:
            px = fetch_price(sym)
        except Exception as e:
            out["failed"].append({"symbol": sym, "error": str(e)[:80]})
            continue
        entry = float(p.get("entry") or 0)
        atr = p.get("atr_ref") or 0.0
        risk = abs(float(p.get("sl_initial") or p.get("sl") or 0) - entry) or atr
        short = p.get("side") == "short"
        move = (entry - px) if short else (px - entry)
        r_live = (move / risk) if risk else 0.0
        was_legs = sum(m.get("net_usd", 0) for m in p.get("marks", []))
        risk_usd = p.get("risk_usd") or 0
        # Running P/L must be prorated by the quantity STILL open. A position that
        # banked TP1 at 1R has qty_remaining < qty, so its remaining leg can only
        # earn R on the fraction still at risk. Using the full `risk_usd` charged
        # every partial exit twice: on 11 Des this inflated total unrealized from
        # 4.236 to 6.865 (+2.629,50) and pushed the hero equity to 23.144 when the
        # honest figure was 20.514. Positions with qty_remaining == 0 contribute
        # nothing — their result is already banked in `marks`.
        qty = float(p.get("qty") or 0)
        qty_left = float(p.get("qty_remaining") or 0)
        left_frac = (qty_left / qty) if qty > 0 else 0.0
        live_usd = round(r_live * risk_usd * left_frac, 2) if risk_usd else 0.0
        out["usd_open_total"] += live_usd
        out["prices"][sym] = {
            "last": px,
            "r": round(r_live, 2),
            "usd_open": live_usd,
            "locked_usd": round(was_legs, 2),
            "to_sl_pct": round((px - float(p.get("sl") or px)) / px * 100, 2),
            "to_tp1_pct": round((float((p.get("tp") or [px])[0]) - px) / px * 100, 2),
            "side": p.get("side"),
            "entry": entry,
        }

    os.makedirs(CACHE, exist_ok=True)
    tmp = OUT + ".tmp"
    with open(tmp, "w") as f:
        json.dump(out, f)
    os.replace(tmp, OUT)
    print("prices: %d pair (%d gagal) %s" % (
        len(out["prices"]), len(out["failed"]), out["updated"]))


if __name__ == "__main__":
    main()
