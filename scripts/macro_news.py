#!/usr/bin/env python3
"""Macro news feed for the dashboard carousel.

Pulls a handful of public RSS feeds from outlets that break macro prints
(CNBC business/economy, BBC business, Investing.com, Cointelegraph), keeps the
items that matter to a 1H book, and writes one JSON cache the dashboard reads.

Design notes
------------
* No key, no scraping of article bodies: RSS gives title + link + timestamp,
  which is all a "what is being written right now" rail needs. The reader
  follows the link for the full piece.
* Every feed is fetched independently. One dead outlet must not empty the
  carousel, and the previous cache is kept if everything fails.
* Titles arrive in English. That is deliberate: the outlets are the source,
  and paraphrasing someone else's headline into Indonesian would put a claim
  in our voice that the article may not support. The UI labels itself
  "berita sumber" and links out.
* Dedupe on normalised title across outlets: the same wire story often shows
  up in both the business and the economy feed.
"""
import email.utils
import json
import os
import re
import sys
import time
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timedelta, timezone

WIB = timezone(timedelta(hours=7))
OUT = "/home/hermes/.hermes/cache/charts/macro_news.json"

UA = ("Mozilla/5.0 (X11; Linux x86_64) AppleWebKit/537.36 "
      "(KHTML, like Gecko) Chrome/124 Safari/537.36")

# (outlet, region tag, url, per-feed cap)
FEEDS = [
    ("CNBC",      "US", "https://www.cnbc.com/id/100003114/device/rss/rss.html", 6),
    ("CNBC",      "US", "https://www.cnbc.com/id/10000664/device/rss/rss.html", 5),
    ("BBC",       "UK", "https://feeds.bbci.co.uk/news/business/rss.xml", 5),
    ("Investing", "GL", "https://www.investing.com/rss/news.rss", 4),
    ("Cointelegraph", "CR", "https://cointelegraph.com/rss", 3),
]

# Words that make a headline relevant to a 1H crypto book. A headline needs one
# of these to be kept: outlet homepages carry plenty of single-company stories
# (GM promotion, an outage at Principal) that are not macro at all.
KEYS = re.compile(
    r"\b(inflation|cpi|ppi|pce|gdp|fed|fomc|powell|rate|rates|yield|yields|"
    r"treasury|dollar|euro|yen|yuan|ecb|boj|boe|central bank|jobs|payrolls|"
    r"unemployment|retail sales|tariff|trade|oil|gold|bitcoin|crypto|china|"
    r"recession|stimulus|deflation|bond|bonds|opec|import|export|manufacturing|"
    r"economy|economic|imf|world bank|sanction|prices|wholesale|consumer|"
    r"spending|wage|wages|housing|mortgage|default|debt|deficit|surplus|"
    r"industrial|output|supply)\b", re.I)

MAX_ITEMS = 12
OUTLET_LABEL = {
    "CNBC": "CNBC",
    "BBC": "BBC",
    "Investing": "Investing.com",
    "Cointelegraph": "Cointelegraph",
}


def _fetch(url, timeout=12):
    req = urllib.request.Request(url, headers={"User-Agent": UA,
                                               "Accept": "application/rss+xml, application/xml, text/xml, */*"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def _parse_date(s):
    """RSS dates come in several shapes. Return epoch seconds or None."""
    s = (s or "").strip()
    if not s:
        return None
    try:
        dt = email.utils.parsedate_to_datetime(s)
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return int(dt.timestamp())
    except (TypeError, ValueError):
        pass
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S%z", "%Y-%m-%dT%H:%M:%SZ"):
        try:
            dt = datetime.strptime(s, fmt)
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return int(dt.timestamp())
        except ValueError:
            continue
    return None


def _clean(s):
    """RSS description is HTML. Strip tags, collapse whitespace, cap length."""
    txt = re.sub(r"<[^>]+>", " ", s or "")
    txt = txt.replace("&amp;", "&").replace("&quot;", '"').replace("&#39;", "'")
    txt = txt.replace("&nbsp;", " ").replace("&lt;", "<").replace("&gt;", ">")
    return " ".join(txt.split())[:240].strip()


def _norm(title):
    return re.sub(r"[^a-z0-9]+", " ", (title or "").lower()).strip()


def parse_feed(raw, outlet, region, cap):
    out = []
    try:
        root = ET.fromstring(raw)
    except ET.ParseError:
        return out
    ch = root.find("channel")
    items = (ch if ch is not None else root).findall("item")
    # Filter BEFORE the cap. Capping first lets single-company stories
    # (promotions, outages) consume a feed's whole quota and the kept count
    # drops to zero on a day the macro news is simply further down the page.
    for it in items:
        title = " ".join((it.findtext("title") or "").split())
        link = (it.findtext("link") or "").strip()
        ts = _parse_date(it.findtext("pubDate"))
        if not title or not link or not ts:
            continue
        if not KEYS.search(title):
            continue
        if len(out) >= cap:
            break
        out.append({
            "title": title[:180],
            "link": link,
            "source": OUTLET_LABEL.get(outlet, outlet),
            "region": region,
            "ts": ts,
            "wib": datetime.fromtimestamp(ts, WIB).strftime("%d-%m %H:%M"),
            "desc": _clean(it.findtext("description")),
        })
    return out


def fetch_all():
    items = []
    for outlet, region, url, cap in FEEDS:
        try:
            raw = _fetch(url)
            got = parse_feed(raw, outlet, region, cap)
            items.extend(got)
            print("  %-28s %2d kept" % (outlet + "/" + region, len(got)))
        except Exception as e:  # noqa: BLE001 - one bad outlet must not stop the rest
            print("  %-28s FAILED %s" % (outlet + "/" + region, type(e).__name__))
    # Newest first, then drop duplicates by normalised title. Sorting before
    # dedupe keeps the freshest copy when a wire story appears in two feeds.
    items.sort(key=lambda x: -x["ts"])
    # Near-duplicates matter more than exact ones: four outlets describing the
    # same PPI print in different words would fill the rail with one story.
    # Jaccard turned out too strict (short headlines, heavy stopword load), so
    # two titles collapse when they share at least three content words
    # (>=4 chars) OR one is half-contained in the other.
    seen, toks, picked = set(), [], []
    for it in items:
        k = _norm(it["title"])[:90]
        if k in seen:
            continue
        tk = {w for w in k.split()
              if len(w) >= 4 and w not in {"with", "from", "that", "this", "what",
                                           "here", "says", "amid", "after", "over"}}
        dup = False
        for p in toks:
            shared = len(tk & p)
            if shared >= 3 or shared / max(1, min(len(tk), len(p))) >= 0.5:
                dup = True
                break
        if dup:
            continue
        seen.add(k)
        toks.append(tk)
        picked.append(it)
        if len(picked) >= MAX_ITEMS:
            break
    return picked


def main():
    now = int(time.time())
    print("macro news:", datetime.fromtimestamp(now, WIB).strftime("%d-%m-%Y %H:%M WIB"))
    rows = fetch_all()
    if not rows:
        print("  all feeds failed — keeping previous cache")
        return 1 if not os.path.exists(OUT) else 0
    payload = {
        "updated_ts": now,
        "updated_wib": datetime.fromtimestamp(now, WIB).strftime("%d-%m-%Y %H:%M"),
        "rows": rows,
    }
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    tmp = OUT + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=1)
    os.replace(tmp, OUT)
    print("  saved %d items -> %s" % (len(rows), OUT))
    for r in rows[:4]:
        print("   -", r["source"], "|", r["title"][:90])
    return 0


if __name__ == "__main__":
    sys.exit(main())
