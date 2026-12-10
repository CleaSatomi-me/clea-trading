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

    # Equity parts, so the dashboard can show a live equity number instead of the
    # value frozen at the last hourly build. `eq_base` is the ledger's stored
    # equity; the page replaces the locked part with the running part recomputed
    # from live prices. Without these fields the browser would have to guess the
    # split and would double-count locks it cannot see.
    out["eq_base"] = round(float(led.get("equity") or 0), 2)
    out["eq_start"] = round(float(led.get("equity_start") or 10000.0), 2)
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
        out["usd_open_total"] += round(r_live * risk_usd, 2) if risk_usd else 0.0
        out["prices"][sym] = {
            "last": px,
            "r": round(r_live, 2),
            "usd_open": round(r_live * risk_usd, 2) if risk_usd else 0.0,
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
