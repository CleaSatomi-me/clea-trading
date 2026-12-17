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
import html as _html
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
    # Bitcoin Magazine: reachable only at /feed (the /rss path 301s to an HTML
    # page). Lookonchain was requested too but is not reachable from this box:
    # lookonchain.com times out (DNS resolves, TCP never connects), its Medium
    # mirror returns a single FAQ item, xurl has no auth, and the public X
    # mirrors answer 410/451. Left out rather than stubbed.
    ("Bitcoin Magazine", "CR", "https://bitcoinmagazine.com/feed", 3),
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

# Telegram channels with WEB PREVIEW enabled (t.me/s/<name>). Only official,
# verified or brand-owned channels belong here: a "theblock" handle turned out
# to be a random trader's diary and a "bitcoinnews" channel carries scam ads,
# so the badge/title is checked before adding. Channels whose preview is
# disabled (lookonchain, coindesk, zerohedge, DeItaone, firstsquawk, tier10k,
# unusual_whales, barchart, reuters, cnbc, coinmarketcap, BitcoinMagazine)
# return a profile page with no messages -- they cannot be read this way.
TG_FEEDS = [
    ("Bloomberg",     "https://t.me/s/bloomberg", 3),
    ("Watcher Guru",  "https://t.me/s/watcherguru", 3),
    ("FinancialJuice", "https://t.me/s/financialjuice", 3),
]

MAX_ITEMS = 16
MAX_AGE_H = 72
OUTLET_LABEL = {
    "CNBC": "CNBC",
    "BBC": "BBC",
    "Investing": "Investing.com",
    "Cointelegraph": "Cointelegraph",
    "Bitcoin Magazine": "Bitcoin Magazine",
    # Brand only; the dashboard marks Telegram provenance in the link label
    # ("Baca di Telegram") so the small badge stays one line on a phone.
    "Bloomberg": "Bloomberg",
    "Watcher Guru": "Watcher Guru",
    "FinancialJuice": "FinancialJuice",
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


def _image(it):
    """Best available article image, or ''. Outlets expose it four ways.

    Order: explicit media:thumbnail (BBC), media:content image (some WP feeds),
    enclosure of an image type (Investing.com, Cointelegraph), then the first
    <img> inside the content/description HTML (Bitcoin Magazine). CNBC's RSS
    carries none of these -- an item without one renders text-only, which is
    still complete, so a missing image is not a reason to drop the story.
    """
    media_ns = "{http://search.yahoo.com/mrss/}"
    for el in it.iter():
        tag = el.tag.split("}")[-1]
        url = (el.attrib.get("url") or "").strip()
        if not url:
            continue
        if tag == "thumbnail" and el.tag.startswith(media_ns):
            return url
        if tag == "content" and el.tag.startswith(media_ns) and el.attrib.get("medium") in (None, "image"):
            return url
        if tag == "enclosure" and (el.attrib.get("type") or "").startswith("image/"):
            return url
    html = (it.findtext("{http://purl.org/rss/1.0/modules/content/}encoded") or "") + \
           (it.findtext("description") or "")
    m = re.search(r'<img[^>]+src=["\']([^"\']+)', html, re.I)
    return m.group(1) if m else ""


def _sanitize(raw):
    """Escape bare ampersands so strict XML parsers accept WordPress feeds.

    Bitcoin Magazine emits &nbsp; / &#8217; without the entities being declared,
    which makes ElementTree raise "undefined entity" and would silently drop
    the whole feed. Only untouched & are rewritten; existing entities stay.
    """
    txt = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw
    return re.sub(r"&(?!(?:amp|lt|gt|quot|apos|#\d+|#x[0-9a-fA-F]+);)", "&amp;", txt)


def parse_feed(raw, outlet, region, cap):
    out = []
    try:
        root = ET.fromstring(_sanitize(raw))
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
            "img": _image(it),
        })
    return out


def parse_telegram(raw, outlet, cap):
    """Read messages off a public channel's web preview (t.me/s/<name>).

    The preview is a plain HTML page: one `tgme_widget_message_wrap` block per
    post, with the text in `tgme_widget_message_text`, the photo as a CSS
    background-image and the time in a <time datetime=...>. No API, no login,
    no bot token -- which is why this exists at all.

    Extraction limits worth knowing: a post with the photo in an album carries
    several blocks pointing at the same post id, so the id is de-duplicated;
    a text that is only a link has no headline and is skipped.
    """
    out, seen_post = [], set()
    html = raw.decode("utf-8", "replace") if isinstance(raw, bytes) else raw
    label = OUTLET_LABEL.get(outlet, outlet)
    for blk in html.split("tgme_widget_message_wrap")[1:]:
        post = re.search(r'data-post="([^"]+)"', blk)
        body = re.search(r'class="tgme_widget_message_text[^"]*"[^>]*>(.*?)</div>', blk, re.S)
        if not post or not body:
            continue
        pid = post.group(1)
        if pid in seen_post:
            continue
        tm = re.search(r'<time[^>]+datetime="([^"]+)"', blk)
        ts = _parse_date(tm.group(1)) if tm else None
        if not ts:
            continue
        txt = re.sub(r"<br\s*/?>", " ", body.group(1))
        txt = re.sub(r"<[^>]+>", "", txt)
        # Numeric entities (&#036; = $) arrive straight from Telegram; only a
        # full unescape gets those, the manual &amp; swaps left "&#036;46,000".
        txt = _html.unescape(txt).replace("\xa0", " ")
        txt = " ".join(txt.split())
        # FinancialJuice tags its headlines with a trailing "|FJ" marker (their
        # house style on both TG and the site). It is not part of the headline.
        txt = re.sub(r"\s*\|?\s*FJ\s*$", "", txt).strip()
        if not txt:
            continue
        # First sentence becomes the headline, the rest the standfirst. A
        # 3-line headline slot on a 200-char post would otherwise be one
        # ellipsis with no information in it.
        m = re.match(r"(.{40,190}?[.!?])\s+(.*)", txt)
        title, desc = (m.group(1), m.group(2)) if m else (txt[:190], "")
        if not KEYS.search(title + " " + desc):
            continue
        if len(out) >= cap:
            break
        ext = re.search(r"https?://(?!t\.me/)\S+", txt)
        link = ext.group(0).rstrip(".,)") if ext else "https://t.me/" + pid
        img = ""
        mi = re.search(r"background-image:url\(['\"]?([^)'\"]+)", blk)
        if mi:
            img = mi.group(1).replace("&amp;", "&")
        seen_post.add(pid)
        out.append({
            "title": title[:180],
            "link": link,
            "source": label,
            "region": "TG",
            "ts": ts,
            "wib": datetime.fromtimestamp(ts, WIB).strftime("%d-%m %H:%M"),
            "desc": desc[:240],
            "img": img,
            "via": "telegram",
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
    for outlet, url, cap in TG_FEEDS:
        try:
            got = parse_telegram(_fetch(url), outlet, cap)
            items.extend(got)
            print("  %-28s %2d kept" % (outlet + "/TG", len(got)))
        except Exception as e:  # noqa: BLE001 - same isolation rule as RSS
            print("  %-28s FAILED %s" % (outlet + "/TG", type(e).__name__))
    # A headline older than three days is not "what is being written now".
    # Without this, a dormant channel (Bloomberg's TG preview still shows
    # posts from last February) or a feed that failed to refresh would slide
    # months-old news into the rail on a quiet hour.
    cutoff = time.time() - MAX_AGE_H * 3600
    items = [it for it in items if it["ts"] >= cutoff]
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
