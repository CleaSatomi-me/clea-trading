#!/usr/bin/env python3
"""Render the paper-trade ledger into one self-contained HTML dashboard.

No server, no tunnel, no external assets: the output is a single file you can
open on a phone. Regenerated on every paper tick so it can never drift from
the ledger it claims to describe.

The template uses @@TOKEN@@ placeholders and str.replace() -- never %-formatting.
CSS is full of "100%" and "%s"-looking sequences, and %-formatting on a template
that contains raw percent signs has already broken this file twice.

Usage: /usr/bin/python3 dashboard.py [out.html]
"""
import json
import re
import os
import sys
import time
import datetime

CACHE = os.path.expanduser("~/.hermes/cache/paper")
LEDGER = os.path.join(CACHE, "ledger.json")
FEED = "/home/hermes/.hermes/cache/charts/signals_latest.json"
FEED_V3 = "/home/hermes/.hermes/cache/charts/signals_v3.json"
OUT = sys.argv[1] if len(sys.argv) > 1 else os.path.join(CACHE, "dashboard.html")
WIB = datetime.timezone(datetime.timedelta(hours=7))
START = 10000.0

KIND_ID = {
    "sl_langsung_dilawan": "masuk lalu dibalas",
    "sl_bergerak_lalu_balik": "untung lalu balik",
    "sl_tidak_bergerak": "tidak bergerak",
    "sl_kena_sweep": "kena sapuan",
    "tp1_lalu_be": "Target 1 lalu titik impas",
    "tidak_terbaca": "tidak terbaca",
}
KCOL = {
    "sl_langsung_dilawan": "#ff5f6d",
    "sl_bergerak_lalu_balik": "#ffb454",
    "sl_tidak_bergerak": "#a75cff",
    "sl_kena_sweep": "#37d5ff",
    "tp1_lalu_be": "#2ee6a1",
    "tidak_terbaca": "#8b98a8",
}


def load(path, default=None):
    try:
        with open(path) as f:
            return json.load(f)
    except Exception:
        return default


def fmt_usd(x):
    s = "{:,.2f}".format(x)
    return s.replace(",", "\x00").replace(".", ",").replace("\x00", ".")


def fmt_r(x, spc=True):
    """R and percent values, comma decimal to match the money format."""
    t = "%+.2fR" % x
    t = t.replace(".", ",")
    return (" " + t) if spc else t


def fmt_px(x):
    a = abs(x)
    if a >= 1000:
        d = 2
    elif a >= 100:
        d = 3
    elif a >= 1:
        d = 4
    elif a >= 0.01:
        d = 5
    else:
        d = 7
    return ("{:.%df}" % d).format(x)


def wib(ts):
    if not ts:
        return "-"
    return datetime.datetime.fromtimestamp(ts, WIB).strftime("%d/%m %H:%M")


def esc(s):
    return (str(s).replace("&", "&amp;").replace("<", "&lt;")
            .replace(">", "&gt;").replace('"', "&quot;"))


# Prose written before the no-abbreviation rule (post-mortems, findings) is
# already on disk, and rewriting history would falsify what was recorded. So the
# expansion happens at RENDER time, on our own text only -- never on the news
# rail, where the words belong to the outlet.
SPELL = [
    ("SL_BE", "stop loss di titik impas"),
    ("TP1", "target 1"), ("TP2", "target 2"), ("TP3", "target 3"),
    ("MFE", "pergerakan menguntungkan"), ("MAE", "pergerakan merugikan"),
    ("ATR", "rentang gerak rata-rata"),
    ("RR", "rasio risiko"),
    ("avg", "rata-rata"),
    ("BE", "titik impas"),
    ("SL", "stop loss"),
    ("TP", "target"),
    # English shorthand that slipped into notes written earlier. Expanded for the
    # same reason as the trading codes: the page is read in Indonesian, and a
    # bare "vs"/"win"/"loss" makes the reader switch language mid-sentence.
    ("adverse", "pergerakan melawan arah"),
    ("bars", "bar"),
    # Self-mappings: they pin an already-correct phrase behind a sentinel so a
    # shorter word inside it ("loss" in "stop loss") cannot rewrite it into
    # "stop rugi". Longest-key-first ordering puts these ahead of the short ones.
    ("stop loss", "stop loss"),
    ("take profit", "take profit"),
    ("vs", "dibanding"),
    ("win", "menang"),
    ("loss", "rugi"),
    ("leg", "porsi"),
    ("equity", "nilai akun"),
    ("winrate", "persentase menang"),
    ("Payoff", "imbalan"),
    ("payoff", "imbalan"),
    ("bucket", "kelompok"),
    ("baseline", "acuan"),
    ("drift", "selisih"),
    ("ratio", "rasio"),
    ("symbol", "simbol"),
    ("sym", "simbol"),
    ("sig", "sinyal"),
    ("field", "kolom"),
]


EXIT_LABEL = {
    "SL": "kena stop loss",
    "SL_BE": "stop di titik impas",
    "TP1": "target 1 tercapai",
    "TP2": "target 2 tercapai",
    "TP3": "target 3 tercapai",
}


def exit_label(raw):
    """Ledger exit codes are machine values; the table shows words.

    "SL_BE" in a results column is read as a ticker symbol before it is read as
    an outcome, and a reader should not need the post-mortem essay to decode a
    cell. Unknown codes fall through unchanged so a new engine outcome is
    visible rather than silently blanked.
    """
    return EXIT_LABEL.get((raw or "").strip(), (raw or "").replace("_", " ").lower())


def hi(text):
    """Emphasise the numbers in a sentence and spell out the jargon around them.

    A sentence like "MFE 0.84R, lalu berbalik menembus stop" buries its one
    measurable fact mid-line; the reader has to hunt for it. Numbers are wrapped
    in <b> so the eye lands on them first, and abbreviations are expanded
    because "MFE" and "BE" are internal shorthand, not words a reader should
    have to decode.

    Order matters: abbreviations become sentinels BEFORE numbers are wrapped,
    otherwise the "1" in "target 1" would be bolded as if it were a measurement.
    """
    out = esc(text)
    # Sentinels must contain NO digits: the number pass below would bold the
    # index inside them. Private-use codepoints are safe and never appear in
    # normal text.
    sent = {}
    # Longest key first, so "winrate" is not eaten by "win" and turned into
    # "menangrate" -- a word that then no longer matches its own entry.
    for i, (k, v) in enumerate(sorted(SPELL, key=lambda kv: -len(kv[0]))):
        pat = r"(?<![A-Za-z0-9_])" + re.escape(k) + r"(?![A-Za-z0-9_])"
        mark = chr(0xE000 + i % 4096)
        out, n = re.subn(pat, mark, out)
        if n:
            sent[mark] = v
    # A number: optional sign, then either a thousands-grouped integer
    # (1.234) or a plain one, then one decimal group, then an optional unit.
    # Written this way because the loose `[\d.,]*` version stopped at the
    # decimal point ("0.84R" became <b>0</b>.84R) and swallowed the sentence
    # comma ("bar 12," was bolded with its comma).
    num = r"(?<![\w.,%>])[-+−]?(?:\d{1,3}(?:\.\d{3})+|\d+)(?:[.,]\d+)?\s?(?:%|R\b|×)?"

    def _b(m):
        raw = m.group(0)
        core, tail = raw.rstrip(), raw[len(raw.rstrip()):]
        return '<b class="dnum">%s</b>%s' % (core, tail)

    out = re.sub(num, _b, out)
    for mark, v in sent.items():
        out = out.replace(mark, v)
    return out


def spark(values, w=680, h=132, pad=10):
    """SVG area + line with a vertical fade. No JS, no libraries."""
    if len(values) < 2:
        return ""
    lo, hi = min(values), max(values)
    if hi - lo < 1e-9:
        hi = lo + 1
    n = len(values)
    xs = [pad + i * (w - 2 * pad) / (n - 1) for i in range(n)]
    ys = [h - pad - (v - lo) * (h - 2 * pad) / (hi - lo) for v in values]
    pts = " ".join("%.1f,%.1f" % (x, y) for x, y in zip(xs, ys))
    area = ("M %.1f,%.1f L " % (xs[0], ys[0])
            + " L ".join("%.1f,%.1f" % (x, y) for x, y in zip(xs[1:], ys[1:]))
            + " L %.1f,%.1f L %.1f,%.1f Z" % (xs[-1], h, xs[0], h))
    up = values[-1] >= values[0]
    col = "#2ee6a1" if up else "#ff5f6d"
    return (
        '<svg class="sp" viewBox="0 0 %d %d" preserveAspectRatio="none">'
        '<defs><linearGradient id="sg" x1="0" y1="0" x2="0" y2="1">'
        '<stop offset="0" stop-color="%s" stop-opacity=".38"/>'
        '<stop offset="1" stop-color="%s" stop-opacity="0"/></linearGradient></defs>'
        '<path d="%s" fill="url(#sg)"/>'
        '<polyline points="%s" fill="none" stroke="%s" stroke-width="2.5" '
        'stroke-linejoin="round" stroke-linecap="round" '
        'style="filter:drop-shadow(0 0 6px %s66)"/>'
        '<circle cx="%.1f" cy="%.1f" r="4" fill="%s"/>'
        '</svg>' % (w, h, col, col, area, pts, col, col,
                    xs[-1], ys[-1], col)
    )


def fmt_countdown(secs):
    """Coarse but unambiguous: the ticker answers 'how soon', not 'to the second'.

    Spelled out ("menit"/"hari"), because a two-letter ticker shorthand
    ("mnt", "hr") makes the reader decode before they can use the number.
    """
    if secs < 0:
        return "sudah lewat"
    m = secs // 60
    if m < 1:
        return "sekarang"
    if m < 60:
        return "%d menit" % m
    h = m / 60.0
    if h < 24:
        return ("%.1f jam" % h).replace(".", ",")
    days = int(h / 24)
    return "%d hari" % days


def build_ticker():
    """Macro ticker under the hero. Degrades to '' if the cache is missing."""
    try:
        with open("/home/hermes/.hermes/cache/charts/econ_events.json") as f:
            events = json.load(f)
    except Exception:  # noqa: BLE001 - a missing cache must not break the page
        return ""
    if not events:
        return ""
    now = int(time.time())
    items = []
    for e in events:
        imp = e.get("impact", "Low")
        cls = {"High": "hi", "Medium": "md"}.get(imp, "lo")
        secs = e["ts"] - now
        if secs < 0:
            cls += " past"
        bits = ['<span class="imp"></span>',
                '<span class="when">%s</span>' % esc(e.get("wib", "")),
                '<span class="ctry">%s</span>' % esc(e.get("country", "")),
                "<b>%s</b>" % esc(e.get("title", ""))]
        if secs >= 0:
            # data-ts lets the client recompute this every minute. A countdown
            # baked at build time is wrong within 60 seconds and the page is
            # left open for hours.
            bits.append('<span class="when cd" data-ts="%d">%s lagi</span>'
                        % (e["ts"], fmt_countdown(secs)))
        else:
            # Backfilled releases carry no countdown, so without this label a
            # past print reads exactly like something still ahead. The wording
            # matches the panel row.
            bits.append('<span class="when">sudah rilis</span>')
        fc = e.get("forecast") or ""
        pv = e.get("previous") or ""
        if fc or pv:
            tip = []
            if fc:
                tip.append("perkiraan %s" % fc)
            if pv:
                tip.append("sebelumnya %s" % pv)
            bits.append('<span class="fc">%s</span>' % esc(" · ".join(tip)))
        items.append('<div class="tkick %s"><span class="tkin">%s</span></div>'
                     % (cls, "".join(bits)))
    if not items:
        return ""
    # One headline at a time, swapped by JS. The old marquee slid the whole feed
    # sideways, which reads as decoration and cannot be read at a glance: by the
    # time you focus on a line it has moved. A rotator shows one complete
    # headline, then replaces it -- the form factor news tickers actually use.
    row = "".join(items)

    # Vertical rows for the tap-to-open panel. Mobile has no room for a scrolling
    # ribbon: at 390px the label alone eats half the width and each item is wider
    # than the viewport, so the bar reads as a smear. A dot plus a panel is the
    # honest mobile form of the same information.
    prows = []
    for e in events:
        imp = e.get("impact", "Low")
        cls = {"High": "hi", "Medium": "md"}.get(imp, "lo")
        secs = e["ts"] - now
        if secs < 0:
            cls += " past"
        vals = []
        if e.get("forecast"):
            vals.append("perkiraan %s" % e["forecast"])
        if e.get("previous"):
            vals.append("sebelumnya %s" % e["previous"])
        left = (('<span class="tpl cd" data-ts="%d">%s lagi</span>'
                 % (e["ts"], fmt_countdown(secs))) if secs >= 0
                else '<span class="tpl">sudah rilis</span>')
        prows.append(
            '<div class="tpi %s"><div class="tprow"><span class="tpd">%s</span>'
            '<span class="tpc">%s</span><span class="tpb">%s</span>%s</div>%s</div>'
            % (cls, esc(e.get("wib", "")), esc(e.get("country", "")),
               esc(e.get("title", "")), left,
               ('<div class="tpv">%s</div>' % esc(" · ".join(vals))) if vals else ""))
    try:
        with open("/home/hermes/.hermes/cache/charts/econ_events_meta.json") as f:
            stamp = json.load(f).get("fetched_wib", "")
    except Exception:  # noqa: BLE001
        stamp = ""
    lab = ('<button class="ticklab" type="button" aria-expanded="false" '
           'aria-controls="tp" id="tickbtn" title="Lihat kalender makro">'
           '<span class="led"></span><span class="lbtxt">Kalender makro</span>')
    if stamp:
        lab += ('<span class="lbdate" style="color:#5f7285;letter-spacing:.3px;'
                'text-transform:none">%s</span>' % esc(stamp))
    lab += '<span class="chev">▾</span></button>'
    # The header used to repeat the fetch date, which every row already carries.
    # Keeping only the two times that actually differ (data snapshot vs clock)
    # lets both fit on one line at 390px; the full stamp stays as a tooltip.
    datestr = esc(stamp.replace(" WIB", "") or "—")
    panel = ('<div class="tpanel" id="tp" role="region" aria-label="Kalender makro">'
             '<div class="tphead" title="Data diambil %s">Kalender makro'
             '<span class="tplive" id="tplive" data-fetched="%s"></span></div>%s</div>' % (
                 datestr, esc((stamp.split(" ")[1] if " " in stamp else "") or "—"),
                 "".join(prows)))
    return ('<div class="ticker" id="ticker">' + lab
            + '<div class="tickwrap"><div class="ticktrack">%s</div></div>'
            % row + '<div class="tpbd" id="tpbd"></div>' + panel + "</div>")


def build_macro_pills():
    """Pill row of the latest released high-impact prints (actual vs forecast).

    Reads the TradingView-sourced cache written by econ_results.py. ForexFactory
    -- the source the ticker uses -- carries no `actual` field at all, so this
    panel cannot be derived from econ_events.json; the split is intentional.

    Direction is coloured green/red as above/below forecast, which is a
    statement about the number, not about whether the print is good for risk.
    A hot inflation print is "above" and coloured green here while being bad
    news for a long book -- the label says above, it does not say bullish.
    """
    try:
        with open('/home/hermes/.hermes/cache/charts/econ_results.json') as f:
            d = json.load(f)
    except Exception:  # noqa: BLE001
        return '<span class="mf">Belum ada hasil rilis.</span>', 0
    rows = d.get('rows') or []
    if not rows:
        return '<span class="mf">Belum ada hasil rilis.</span>', 0

    def clean(v):
        """Trim trailing zeros so 4.2500% reads 4.25% but 220B stays 220B."""
        s = str(v or '').strip()
        if not s:
            return '—'
        try:
            f = float(s.replace(',', ''))
            return ('%.4f' % f).rstrip('0').rstrip('.') if f != int(f) else '%d' % int(f)
        except (TypeError, ValueError):
            return esc(s)

    out = []
    for r in rows[:12]:
        cls = {'above': 'up', 'below': 'down'}.get(r.get('dir'), 'flat')
        arrow = {'above': '▲', 'below': '▼', 'inline': '='}.get(r.get('dir'), '·')
        unit = r.get('unit') or ''
        act = clean(r.get('actual')) + unit
        fc = clean(r.get('forecast')) + unit if r.get('forecast') not in (None, '') else '—'
        out.append(
            '<span class="mpill %s" title="%s · %s — actual %s, forecast %s, previous %s">'
            '<span class="mk">%s</span><span class="mt">%s</span>'
            '<span class="mv">%s</span><span class="dir">%s</span>'
            '<span class="mf">fc %s</span></span>'
            % (cls, esc(r.get('wib', '')), esc(r.get('title', '')),
               esc(act), esc(fc), esc(clean(r.get('previous'))),
               esc(r.get('country', '')), esc(r.get('title', '')), esc(act),
               arrow, esc(fc)))
    return '<div class="mrow">' + ''.join(out) + '</div>', len(out)



NEWS_JSON = "/home/hermes/.hermes/cache/charts/macro_news.json"
NEWS_EVERY = 6000   # ms each headline sits on screen


def build_news_carousel():
    """One-at-a-time macro news rail, sourced from public outlet RSS.

    This replaces the iframe chart that used to live in .col1: a full-size
    second page inside the overview cost the first screen and the reader
    never reached the numbers. A headline rail is content that belongs on
    the overview.

    Every slide is rendered server-side and the first one carries .on, so a
    reader with JS blocked still sees the newest story rather than an empty
    box. Links open the outlet in a new tab -- the headline is the outlet's
    words; nothing is paraphrased into our voice.
    """
    try:
        with open(NEWS_JSON) as f:
            d = json.load(f)
    except Exception:  # noqa: BLE001 - a missing cache must not break the page
        return ""
    rows = d.get("rows") or []
    if not rows:
        return ""
    slides = []
    for i, r in enumerate(rows):
        cls = " on" if i == 0 else ""
        desc = (r.get("desc") or "").strip()
        img = (r.get("img") or "").strip()
        if not img:
            cls += " nothumb"
        # Lazy + no-referrer: the thumbnail is loaded from the outlet's CDN, and
        # sending our page as the referrer leaks the dashboard URL to 5 outlets.
        # onerror drops the frame so a dead CDN image leaves a clean text slide
        # instead of a broken-image glyph. No width/height guessing: the frame
        # is sized by CSS and object-fit crops.
        thumb = ('<span class="nthumb"><img src="%s" alt="" loading="lazy" '
                 'referrerpolicy="no-referrer" onerror="this.parentNode.remove()">'
                 '</span>' % esc(img)) if img else ""
        slides.append(
            '<a class="nslide%s" href="%s" target="_blank" rel="noopener" '
            'aria-hidden="%s" tabindex="%s">'
            '%s'
            '<span class="ntop"><b class="nsrc">%s</b>'
            '<span class="nwhen">%s WIB</span></span>'
            '<span class="nttl">%s</span>%s'
            '<span class="ncta">%s</span></a>'
            % (cls, esc(r.get("link", "")), "false" if i == 0 else "true",
               "0" if i == 0 else "-1", thumb,
               esc(r.get("source", "")), esc(r.get("wib", "")),
               esc(r.get("title", "")),
               ('<span class="ndesc">%s</span>' % esc(desc)) if desc else "",
               # Telegram items link to a post, not an article -- say so.
               "Baca di Telegram ↗" if r.get("via") == "telegram"
               else "Baca di %s ↗" % esc(r.get("source", ""))))
    dots = "".join(
        '<button class="ndot%s" type="button" data-i="%d" aria-label="Berita %d dari %d">'
        '</button>' % (" on" if i == 0 else "", i, i + 1, len(rows))
        for i in range(len(rows)))
    return (
        '<div class="news" id="news" data-every="%d" role="region" '
        'aria-roledescription="carousel" aria-label="Berita makro dari media">'
        '<div class="ntrack">%s</div>'
        '<div class="nnav">'
        '<button class="nbtn" type="button" id="nprev" aria-label="Berita sebelumnya">‹</button>'
        '<div class="ndots">%s</div>'
        '<button class="nbtn" type="button" id="nnext" aria-label="Berita berikutnya">›</button>'
        '</div>'
        '<div class="nmeta">Sumber: CNBC · BBC · Investing.com · Cointelegraph · '
        'diperbarui %s WIB</div>'
        '</div>' % (NEWS_EVERY, "".join(slides), dots,
                    esc(d.get("updated_wib", ""))))

def favicon_b64(kind):
    """Base64 the favicon assets, tolerating their absence.

    Data URIs keep the dashboard a single portable file -- no sibling image to
    lose when it is copied out of the cache directory. Returns '' on failure so
    a missing asset degrades to a plain tab icon rather than a broken build.
    """
    import base64
    path = {"svg": "/home/hermes/.hermes/cache/paper/favicon.svg",
            "32": "/home/hermes/.hermes/cache/paper/favicon-32.png",
            "180": "/home/hermes/.hermes/cache/paper/favicon-180.png"}[kind]
    try:
        with open(path, "rb") as f:
            return base64.b64encode(f.read()).decode("ascii")
    except Exception:  # noqa: BLE001
        return ""


def main():
    d = load(LEDGER)
    if not d:
        sys.exit("ledger tidak terbaca: %s" % LEDGER)

    closed = d.get("closed", [])
    opens = d.get("open", [])
    equity = d.get("equity", START)
    realized = d.get("realized", 0.0)

    v2c = [p for p in closed if p.get("source") == "v2"]
    oldc = [p for p in closed if p.get("source") != "v2"]

    def stats(rows):
        if not rows:
            return dict(n=0, r=0.0, usd=0.0, win=0.0, avgw=0.0, avgl=0.0, pf=0.0)
        r = sum(p.get("pnl_r", 0) for p in rows)
        usd = sum(p.get("pnl_usd", 0) for p in rows)
        w = [p["pnl_r"] for p in rows if p.get("pnl_r", 0) > 0]
        l = [p["pnl_r"] for p in rows if p.get("pnl_r", 0) <= 0]
        gw = sum(w) if w else 0.0
        gl = abs(sum(l)) if l else 0.0
        return dict(n=len(rows), r=r, usd=usd,
                    win=(len(w) / len(rows) * 100) if rows else 0.0,
                    avgw=(sum(w) / len(w)) if w else 0.0,
                    avgl=(sum(l) / len(l)) if l else 0.0,
                    pf=(gw / gl) if gl else 0.0)

    v3c = [p for p in closed if p.get("source") == "v3"]
    v3o = [p for p in opens if p.get("source") == "v3"]
    v2o = [p for p in opens if p.get("source") == "v2"]

    S = stats(v2c)
    S3 = stats(v3c)
    So = stats(oldc)

    curve = [START]
    for p in sorted(closed, key=lambda x: x.get("closed_at", 0)):
        curve.append(curve[-1] + sum(m.get("net_usd", 0)
                                     for m in p.get("marks", [])))

    usd_closed = sum(sum(m.get("net_usd", 0) for m in p.get("marks", []))
                     for p in closed)
    usd_open = sum(sum(m.get("net_usd", 0) for m in p.get("marks", []))
                   for p in opens)
    risk_open = sum(p.get("risk_usd", 0) for p in opens)
    expo_pct = (risk_open / equity * 100) if equity else 0

    feed = load(FEED, {})
    fsig = feed.get("signals", [])
    fgen = feed.get("generated_wib", "-")

    # ---- Fibonacci filter: outcome attribution once trades exist, candidate
    # distribution while they do not. Never print a rate over an empty sample.
    FIB_LABEL = {"golden": "golden 0,5-0,786", "sweet_spot": "sweet spot 0,618-0,786",
                 "sebagian_golden": "sebagian golden", "di_atas_golden": "di atas golden (>0,5)",
                 "di_bawah_golden": "di bawah golden (>0,786)", "tanpa_leg": "tanpa leg"}
    fib_rows = []
    fib_closed = [p for p in closed if (p.get("feats") or {}).get("fib_kind")]
    if fib_closed:
        from collections import OrderedDict
        agg = OrderedDict()
        for p in fib_closed:
            k = p["feats"]["fib_kind"]
            a = agg.setdefault(k, dict(n=0, r=0.0, w=0))
            a["n"] += 1
            a["r"] += p.get("pnl_r", 0) or 0
            if (p.get("pnl_r", 0) or 0) > 0:
                a["w"] += 1
        for k, a in sorted(agg.items(), key=lambda kv: -kv[1]["n"]):
            fib_rows.append(
                '<tr><td>%s</td><td class="num">%d</td><td class="num">%d%%</td>'
                '<td class="num %s">%s</td></tr>' % (
                    FIB_LABEL.get(k, k), a["n"], round(100 * a["w"] / a["n"]),
                    "up" if a["r"] > 0 else "down",
                    ("+" if a["r"] >= 0 else "") + ("%.2f" % a["r"]).replace(".", ",") + "R"))
        fib_head = "Hasil per lokasi zona"
        fib_note = ("%d trade tertutup sudah punya label fib. Ini yang menentukan apakah "
                    "saringan ini benar-benar membantu atau cuma mempersempit pilihan." % len(fib_closed))
    else:
        from collections import Counter
        _f3 = load(FEED_V3, {})
        feed_sigs = ((feed.get("signals") or []) + (_f3.get("signals") or []))
        cnt = Counter(x.get("fib_kind") for x in feed_sigs if x.get("fib_kind"))
        tot = sum(cnt.values())
        for k, n in sorted(cnt.items(), key=lambda kv: -kv[1]):
            fib_rows.append(
                '<tr><td>%s</td><td class="num">%d</td><td class="num dim2">—</td>'
                '<td class="num dim2">—</td></tr>' % (FIB_LABEL.get(k, k), n))
        fib_head = "Sebaran kandidat saat ini"
        fib_note = ("%d kandidat di feed terakhir membawa label fib. Kolom persentase menang dan R "
                    "kosong karena belum ada satu pun trade berlabel fib yang tutup — "
                    "saringan ini baru dipasang, jadi belum bisa dinilai." % tot)
    fib_rows = fib_rows or ['<tr><td colspan="4" class="dim2">belum ada kandidat berlabel fib</td></tr>']


    ret = (equity / START - 1) * 100
    ret_col = "#2ee6a1" if ret >= 0 else "#ff5f6d"
    ret_sign = "+" if ret >= 0 else ""

    # ---- open positions
    open_rows = []
    for p in opens:
        legs = p.get("marks", [])
        locked = sum(m.get("net_usd", 0) for m in legs)
        st = "menunggu"
        if legs:
            st = "%d leg terealisasi" % len(legs)
        _s = esc(p.get("symbol", ""))
        open_rows.append(
            '<tr data-sym="%s"><td class="sym">%s</td>'
            '<td><span class="pill %s">%s</span></td>'
            '<td class="num">%s</td><td class="num dim2">%s</td>'
            '<td class="num dim2">%s</td>'
            '<td class="num live" data-f="last">–</td>'
            '<td class="num live" data-f="r">–</td>'
            '<td class="dim2">%s</td>'
            '<td class="num %s">%s</td>'
            '<td class="dim2">%s</td></tr>' % (
                _s, _s,
                "up" if p.get("side") == "long" else "down",
                "LONG" if p.get("side") == "long" else "SHORT",
                fmt_px(p.get("entry", 0)), fmt_px(p.get("sl", 0)),
                fmt_px(p.get("tp", [0])[0]), wib(p.get("opened_at")),
                "up" if locked >= 0 else "down",
                ("%+.2f" % locked) if legs else "–", esc(st)))

    # ---- closed rows
    closed_rows = []
    for p in sorted(closed, key=lambda x: x.get("closed_at", 0), reverse=True)[:30]:
        r = p.get("pnl_r", 0)
        cls = "up" if r > 0 else "down"
        src = p.get("source") or "lama"
        closed_rows.append(
            '<tr><td class="sym">%s</td>'
            '<td><span class="pill %s">%s</span></td>'
            '<td><span class="chip %s">%s</span></td>'
            '<td class="num dim2">%s</td>'
            '<td class="num"><span class="badge %s">%s</span></td>'
            '<td class="num %s">%s</td>'
            '<td class="dim2">%s</td></tr>' % (
                esc(p.get("symbol", "").replace("-USDT", "")),
                "up" if p.get("side") == "long" else "down",
                "LONG" if p.get("side") == "long" else "SHORT",
                cls, esc(exit_label(p.get("exit_reason", ""))),
                fmt_px(p.get("entry", 0)), cls, fmt_r(r, spc=False),
                cls, "%+.2f" % p.get("pnl_usd", 0), esc(src)))

    # ---- hourly log rows (one per hour, newest first)
    hlog = load(os.path.join(CACHE, "hourly.json"), []) or []
    h_rows = []
    for r in hlog[:200]:
        de = r.get("d_equity") or 0.0
        cls = "up" if de > 0.001 else ("down" if de < -0.001 else "dim2")
        # Quiet hours: the scanner is paused on purpose, so there is no scan to
        # count. Printing 0 would read as "scanned 119 pairs, found 0 signals"
        # and then as 0 pairs -- a broken scanner. Show a dash and the word.
        q = bool(r.get("quiet"))
        dash = '<span class="dim2">—</span>'
        # A compact pause glyph, not the word "jeda": the first column is the
        # one that sets the table's width, and "08-12 06:00 · jeda" alone was
        # wider than the card, so the whole table overflowed. The glyph is
        # explained by the quiet-hours note right above it.
        stamp = esc(r.get("wib", "")) + (' <span class="dim2" title="jeda malam — scanner berhenti">⏸</span>' if q else "")
        h_rows.append(
        '<tr><td class="dim2">%s</td>'
        '<td class="num dim2">%s</td>'
        '<td class="num">%s</td>'
        '<td class="num">%s</td>'
        '<td class="num">%d</td>'
        '<td class="num">%s</td>'
        '<td class="num %s">%s</td>'
        '<td class="num %s">%s%%</td></tr>' % (
            stamp,
            dash if q else (r.get("pairs") or 0),
            dash if q else (r.get("sig_v2") or 0),
            dash if q else (r.get("sig_v3") or 0),
            r.get("open") or 0,
            fmt_px(r.get("equity") or 0).replace(".", ","),
            cls, (("%+.2f" % de) if de else "0,00").replace(".", ","),
            "up" if (r.get("ret_pct") or 0) > 0 else "down",
            ("%+.2f" % (r.get("ret_pct") or 0)).replace(".", ",")))

    # ---- signal rows
    sig_rows = []
    for s in fsig[:12]:
        sig_rows.append(
            '<tr><td class="sym">%s</td>'
            '<td><span class="pill %s">%s</span></td>'
            '<td class="num">%s</td><td class="num dim2">%s</td>'
            '<td class="num dim2">%s</td>'
            '<td class="dim2">%s</td></tr>' % (
                esc(s.get("sym", "")),
                "up" if s.get("side") == "LONG" else "down",
                esc(s.get("side", "")),
                fmt_px(s.get("entry_lo", 0)), fmt_px(s.get("sl", 0)),
                fmt_px((s.get("tp") or [0])[0]), esc(s.get("tp_basis", ""))))

    rej = feed.get("rejection", {})
    rej_txt = " · ".join("%s %d" % (k, v) for k, v in
                        sorted(rej.items(), key=lambda kv: -kv[1])) or "tidak ada"

    # ---- post-mortem
    pms = load(os.path.join(CACHE, "postmortem.json"), []) or []
    pm_rows = []
    cnt, rsum = {}, {}
    for x in pms:
        k = x.get("kind", "")
        cnt[k] = cnt.get(k, 0) + 1
        rsum[k] = rsum.get(k, 0) + (x.get("pnl_r") or 0)

    mx = max(cnt.values()) if cnt else 1
    pm_bars = []
    for k, v in sorted(cnt.items(), key=lambda kv: -kv[1]):
        pm_bars.append(
            '<div class="barrow">'
            '<span class="barlbl" style="color:%s">%s</span>'
            '<span class="bartrack"><span class="barfill" style="width:%d%%;'
            'background:linear-gradient(90deg,%s,%s55)"></span></span>'
            '<span class="barnum">%d</span>'
            '<span class="barr %s">%s</span></div>' % (
                KCOL.get(k, "#8b98a8"), esc(KIND_ID.get(k, k)),
                max(4, int(round(v / mx * 100))),
                KCOL.get(k, "#8b98a8"), KCOL.get(k, "#8b98a8"), v,
                "up" if rsum.get(k, 0) > 0 else "down", fmt_r(rsum.get(k, 0))))

    for x in pms[:14]:
        k = x.get("kind", "")
        r = x.get("pnl_r") or 0
        pm_rows.append(
            '<tr><td class="dim2">%s</td><td class="sym">%s</td>'
            '<td><span class="pill %s">%s</span></td>'
            '<td class="num"><span class="badge %s">%s</span></td>'
            '<td><b style="color:%s">%s</b></td>'
            '<td class="dim2 ev">%s</td></tr>' % (
                esc(x.get("date", "")),
                esc(x.get("symbol", "").replace("-USDT", "")),
                "up" if x.get("side") == "long" else "down",
                esc((x.get("side") or "").upper()),
                "up" if r > 0 else "down", fmt_r(r, spc=False),
                KCOL.get(k, "#8b98a8"), esc(KIND_ID.get(k, k)),
                hi(x.get("detail", ""))))

    pm_summary = " · ".join("%s %d" % (KIND_ID.get(k, k), v)
                            for k, v in sorted(cnt.items(), key=lambda kv: -kv[1]))

    # ---- findings
    finds = load(os.path.join(CACHE, "findings.json"), []) or []
    find_cards = []
    for f in finds[:8]:
        find_cards.append(
            '<div class="finding"><div class="fh"><span class="ftag">%s</span>'
            '<span class="fdate">%s</span></div>'
            '<div class="ftitle">%s</div><div class="fbody">%s</div></div>' % (
                esc(f.get("tag", "")), esc(f.get("date", "")),
                hi(f.get("title", "")), hi(f.get("body", ""))))

    # One decimal, not rounded to an integer: at 297 trades a single win moves
    # 47.8% to 48.1%, which an integer display swallows -- the reader then asks
    # "why never changes?" (asked, 10 Dec). The ring still reads whole numbers.
    win_pct_dec = round(S["win"], 1)
    win_pct = int(round(S["win"]))
    rcls = "up" if S["r"] >= 0 else "down"

    html = """<!DOCTYPE html>
<html lang="id"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Paper Trade — Clea</title>
<!-- Favicon: SVG first (crisp at any size), then PNG fallbacks for browsers
     that ignore SVG icons, then a tiny ICO-style 32px for legacy tabs.
     Kept inline as data URIs so the single-file dashboard has no extra requests
     and keeps working when opened straight off disk. -->
<link rel="icon" type="image/svg+xml" href="data:image/svg+xml;base64,@@FAVICON_SVG@@">
<link rel="icon" type="image/png" sizes="32x32" href="data:image/png;base64,@@FAVICON_32@@">
<link rel="apple-touch-icon" sizes="180x180" href="data:image/png;base64,@@FAVICON_180@@">
<link rel="mask-icon" href="data:image/svg+xml;base64,@@FAVICON_SVG@@" color="#2ee6a1">
<meta name="theme-color" content="#0d121a">
<style>
:root{
  --bg:#06090e; --panel:rgba(20,26,36,.72); --line:rgba(255,255,255,.075);
  --tx:#e9f0f8; --dim:#8492a3; --dim2:#6b7888;
  --pos:#2ee6a1; --neg:#ff5f6d; --acc:#37d5ff; --violet:#a75cff; --gold:#ffb454;
}
*{box-sizing:border-box}
html{scroll-behavior:smooth}
body{
  margin:0;color:var(--tx);padding:18px 16px 60px;max-width:none;margin:0;
  padding-left:clamp(14px,3vw,44px);padding-right:clamp(14px,3vw,44px);
  font:15px/1.55 -apple-system,BlinkMacSystemFont,"Segoe UI",Inter,Roboto,sans-serif;
  background:
    radial-gradient(880px 460px at 8% -12%,rgba(55,213,255,.13),transparent 62%),
    radial-gradient(760px 420px at 96% -6%,rgba(167,92,255,.15),transparent 60%),
    radial-gradient(600px 300px at 50% 108%,rgba(46,230,161,.07),transparent 65%),
    var(--bg);
  background-attachment:fixed;
  -webkit-font-smoothing:antialiased;
}
a{color:var(--acc);text-decoration:none}

/* ── header ── */
.hero{
  position:relative;border-radius:18px;padding:18px;
  background:linear-gradient(160deg,rgba(28,36,50,.92),rgba(13,18,26,.9));
  border:1px solid var(--line);
  box-shadow:0 18px 44px -22px rgba(0,0,0,.9), inset 0 1px 0 rgba(255,255,255,.05);
  margin-bottom:14px;
  /* No overflow:hidden: it clipped the equity explainer to a 10px sliver at the
     card's bottom edge. The gradient respects border-radius on its own, and no
     child of this card is meant to bleed past it. */
}
.hero:before{
  content:"";position:absolute;inset:0;pointer-events:none;
  background:radial-gradient(520px 200px at 12% 0%,rgba(55,213,255,.16),transparent 70%);
}
.hrow{display:flex;justify-content:space-between;align-items:flex-start;gap:12px;
  position:relative;flex-wrap:wrap}
.brand{display:flex;align-items:center;gap:10px}
.dot{width:9px;height:9px;border-radius:50%;background:var(--pos);
  box-shadow:0 0 0 0 rgba(46,230,161,.6);animation:pulse 2.4s infinite}
@keyframes pulse{
  0%{box-shadow:0 0 0 0 rgba(46,230,161,.55)}
  70%{box-shadow:0 0 0 9px rgba(46,230,161,0)}
  100%{box-shadow:0 0 0 0 rgba(46,230,161,0)}
}
h1{font-size:17px;margin:0;letter-spacing:-.2px;font-weight:650}
.tagline{color:var(--dim);font-size:11.5px;letter-spacing:.2px}
.btn{
  font-size:12px;font-weight:600;padding:7px 13px;border-radius:9px;
  border:1px solid rgba(55,213,255,.4);color:#dff7ff;white-space:nowrap;
  background:linear-gradient(120deg,rgba(55,213,255,.18),rgba(167,92,255,.18));
  transition:.18s;
}
.btn:hover{background:linear-gradient(120deg,rgba(55,213,255,.32),rgba(167,92,255,.32));
  transform:translateY(-1px)}
.eqlabel{color:var(--dim);font-size:10.5px;text-transform:uppercase;
  letter-spacing:1.1px;margin-top:14px}
.eq{display:flex;align-items:baseline;gap:10px;flex-wrap:wrap;margin-top:1px}
.eqnum{font-size:40px;font-weight:750;letter-spacing:-1.8px;line-height:1.05;
  background:linear-gradient(100deg,#fff 20%,#9fe9ff 60%,#c9a7ff 100%);
  -webkit-background-clip:text;background-clip:text;color:transparent}
.chipret{font-size:14px;font-weight:700;padding:3px 10px;border-radius:20px;
  border:1px solid currentColor;background:rgba(255,255,255,.04)}
.herofoot{display:flex;gap:14px;flex-wrap:wrap;margin-top:9px;
  color:var(--dim);font-size:12px}
.split{display:flex;flex-wrap:wrap;gap:7px;margin-top:10px}
.spt{white-space:nowrap;font-size:11.5px;color:var(--dim);
  background:rgba(255,255,255,.045);border:1px solid var(--line);
  border-radius:7px;padding:3px 9px}
.spt b{font-weight:700;margin-left:2px}
/* Equity as a placeholder button instead of a permanent paragraph: the three
   split lines plus the bandnote were ~5 rows of prose sitting between the hero
   and the tabs, so the numbers a visitor came for were pushed below the fold on
   a phone. The value stays visible; the explanation waits to be asked for. */
.eqbtn{display:inline-flex;align-items:center;gap:5px;margin-top:5px;
  font-size:10.5px;font-weight:650;letter-spacing:.2px;color:#8ea6bd;
  background:rgba(255,255,255,.045);border:1px solid var(--line);
  border-radius:999px;padding:3px 10px 3px 9px;cursor:pointer;
  font-family:inherit;line-height:1.5;white-space:nowrap;
  transition:color .15s,border-color .15s}
.eqbtn:hover{color:#cfe6f5;border-color:rgba(55,213,255,.34)}
.eqbtn .qi{display:inline-flex;align-items:center;justify-content:center;
  width:13px;height:13px;border-radius:50%;font-size:9px;font-weight:800;
  background:rgba(55,213,255,.16);color:#8fe4ff;border:1px solid rgba(55,213,255,.3)}
.eqbtn[aria-expanded="true"]{color:#cfe6f5;border-color:rgba(55,213,255,.34)}
/* Live delta next to the chip: tiny, so it never competes with the equity
   number itself, and empty until prices.json has been polled once. */
.sptnum{font-size:11px;font-weight:700;font-variant-numeric:tabular-nums;
  padding:2px 7px;border-radius:999px;border:1px solid var(--line);
  background:rgba(255,255,255,.045);color:var(--dim);line-height:1.5}
.sptnum.up{color:#8bf0c8;border-color:rgba(46,230,161,.26);background:rgba(46,230,161,.09)}
.sptnum.down{color:#ffb0b6;border-color:rgba(255,95,109,.26);background:rgba(255,95,109,.09)}
.sptnum:empty{display:none}
.eqpop{position:static;width:auto;max-width:100%;margin:8px 0 0;
  padding:10px 12px;border-radius:10px;font-size:11px;line-height:1.7;
  color:#adbccb;background:#141b26;border:1px solid rgba(55,213,255,.22);
  text-align:left}
.eqpop b{color:#e3edf7;font-weight:650}
.eqpop .eqrow{display:flex;justify-content:space-between;gap:10px;
  padding:2px 0;font-variant-numeric:tabular-nums}
.eqpop .eqrow .k{color:var(--dim)}
.eqpop hr{border:0;border-top:1px solid var(--line);margin:8px 0}
.eqwrap{position:relative;display:inline-block}
/* Disclaimer as a pill: it must stay on the page (the numbers are unproven) but
   a full warning card repeated the hero's own tagline and cost a whole block
   above the tables on a phone. */
.pills{display:flex;flex-wrap:wrap;gap:7px;margin:-2px 0 13px}
.dpill{display:flex;align-items:flex-start;gap:7px;max-width:100%;
  font-size:10.5px;line-height:1.5;color:#c7b48a;
  background:rgba(120,96,42,.13);border:1px solid rgba(190,155,70,.28);
  border-radius:12px;padding:5px 11px 5px 10px}
/* The label must not break mid-phrase: as an inline <b> "Belum terbukti" split
   across the wrap ("Belum" / "terbukti") and stranded the em dash. It is its own
   non-wrapping token, with the sentence starting cleanly on the next line. */
.dpill b{color:#e0c98a;font-weight:650;white-space:nowrap;margin-right:1px}
.dpill .dash{color:#8e7d5c}
.dpill .dtx{display:block;min-width:0;flex:1 1 auto}
.dpill .dotw{flex:0 0 auto;width:6px;height:6px;border-radius:50%;
  background:var(--gold);box-shadow:0 0 0 3px rgba(255,180,84,.14)}
/* Released macro prints. The ticker answers "what is coming"; this answers
   "what came out", which the ticker can never show because it drops events the
   moment they print. Pill row instead of a table: one line per print, readable
   at 390px without a horizontal scroll. */
.mrow{display:flex;flex-wrap:wrap;align-items:center;gap:7px;margin-bottom:11px}
.mlead{font-size:10px;text-transform:uppercase;letter-spacing:.9px;
  color:var(--dim);font-weight:700;margin-right:2px}
.mpill{display:inline-flex;align-items:center;gap:6px;max-width:100%;min-width:0;
  font-size:10.5px;line-height:1.45;color:#c3cedb;
  background:rgba(255,255,255,.045);border:1px solid var(--line);
  border-radius:999px;padding:3px 9px 3px 7px}
.mpill .mk{font-size:9px;font-weight:800;letter-spacing:.5px;flex:0 0 auto;
  color:#8ea6bd;background:rgba(255,255,255,.06);border-radius:4px;padding:0 4px}
/* Only the event name may shrink: a long title must truncate before it pushes
   the actual/forecast pair out of the card. The numbers never ellipsize. */
.mpill .mt{color:#dbe6f0;font-weight:600;flex:0 1 auto;min-width:0;
  overflow:hidden;text-overflow:ellipsis;white-space:nowrap}
.mpill .mv{font-weight:750;font-variant-numeric:tabular-nums;flex:0 0 auto}
.mpill .mf{color:#93a8bd;font-size:10px;flex:0 0 auto}
.mpill.up{border-color:rgba(46,230,161,.26);background:rgba(46,230,161,.08)}
.mpill.up .mv{color:#8bf0c8}
.mpill.down{border-color:rgba(255,95,109,.26);background:rgba(255,95,109,.08)}
.mpill.down .mv{color:#ffb0b6}
.mpill.flat .mv{color:#cfd9e4}
.mpill .dir{font-size:9px;font-weight:700;letter-spacing:.4px;opacity:.85}
.quietbar{margin-top:9px;padding:8px 11px;border-radius:8px;font-size:11px;
  line-height:1.55;color:#c7b48a;background:rgba(120,96,42,.13);
  border:1px solid rgba(190,155,70,.28)}
.quietbar b{color:#e0c98a;font-weight:600}
/* ── macro ticker ──
   Runs under the hero band. Waiting for the user to open a calendar tab is the
   failure mode this fixes: a High-impact print 40 minutes out should be on the
   same screen as the equity number, not one click away.
   The track is duplicated in JS and translated -50% for a seamless loop; hover
   pauses it because a moving line cannot be read closely. */
.ticker{position:relative;overflow:hidden;margin-bottom:14px;border-radius:12px;
  background:linear-gradient(180deg,rgba(22,29,40,.95),rgba(14,19,27,.95));
  border:1px solid var(--line);display:flex;align-items:stretch;min-height:34px;
  box-shadow:inset 0 1px 0 rgba(255,255,255,.035)}
.ticklab{flex:0 0 auto;display:flex;align-items:center;gap:6px;padding:0 12px;
  font:inherit;font-size:9.5px;letter-spacing:1.1px;text-transform:uppercase;color:#8ea3b8;
  background:rgba(255,255,255,.035);border:0;border-right:1px solid var(--line);
  white-space:nowrap;z-index:2;cursor:pointer;border-radius:11px 0 0 11px}
.ticklab:hover{background:rgba(255,255,255,.07);color:#cfdcea}
.ticklab:focus-visible{outline:2px solid var(--acc);outline-offset:-2px}
.ticklab .chev{font-size:8px;opacity:.6;margin-left:2px;transition:transform .18s}
.ticker.open .ticklab .chev{transform:rotate(180deg)}
.ticker.open{z-index:60}
/* Tap-to-open panel. On a phone the ribbon is unreadable -- each item is wider
   than the screen and the label eats half the width -- so the bar collapses to
   one line and the content lives here instead. */
.tpanel{display:none;position:absolute;top:100%;left:0;right:0;margin-top:6px;
  z-index:60;border-radius:12px;border:1px solid var(--line);
  background:linear-gradient(180deg,rgba(24,32,44,.99),rgba(12,17,24,.99));
  box-shadow:0 22px 50px -18px rgba(0,0,0,.95);max-height:min(62vh,420px);
  overflow-y:auto;padding:4px 0}
.ticker.open .tpanel{display:block}
.tphead{font-size:9.5px;letter-spacing:1px;text-transform:uppercase;color:#6f8299;
  padding:8px 13px 6px;border-bottom:1px solid rgba(255,255,255,.06);
  display:flex;align-items:baseline;gap:6px;flex-wrap:wrap}
.tplive{margin-left:auto;letter-spacing:.3px;text-transform:none;color:#7e8fa3;
  white-space:nowrap;flex:0 0 auto}
.tpi{padding:7px 13px;border-bottom:1px solid rgba(255,255,255,.035)}
.tpi:last-child{border-bottom:0}
.tpi.past{opacity:.42}
.tprow{display:flex;align-items:baseline;gap:8px;flex-wrap:wrap}
.tpd{font-size:10.5px;color:#7e8fa3;font-variant-numeric:tabular-nums;flex:0 0 auto}
.tpc{font-size:9px;letter-spacing:.5px;color:#6f8299;border:1px solid rgba(255,255,255,.11);
  border-radius:4px;padding:0 4px;flex:0 0 auto}
.tpb{font-size:12px;color:#e9f0f8;font-weight:600;flex:1 1 auto;min-width:0}
.tpl{font-size:10px;color:#8ea3b8;font-variant-numeric:tabular-nums;flex:0 0 auto}
.tpi.hi .tpl{color:#ff8f99}
.tpi.hi .tpb:before{content:"";display:inline-block;width:5px;height:5px;border-radius:50%;
  background:#ff5d6c;box-shadow:0 0 6px rgba(255,93,108,.8);margin-right:6px;vertical-align:1px}
.tpi.md .tpb:before{content:"";display:inline-block;width:5px;height:5px;border-radius:50%;
  background:#e8b23a;margin-right:6px;vertical-align:1px}
.tpv{font-size:10px;color:#6f8299;margin-top:3px;font-variant-numeric:tabular-nums}
.ticklab .led{width:6px;height:6px;border-radius:50%;background:var(--acc);
  box-shadow:0 0 0 0 rgba(55,213,255,.6);animation:pulse 2.4s infinite}
.tickwrap{position:relative;overflow:hidden;flex:1;min-width:0;height:34px}
.ticktrack{position:relative;height:100%}
/* Crossfade must not overlap. Both items are absolutely stacked, so a plain
   simultaneous opacity swap shows the outgoing and incoming headlines ghosted on
   top of each other for ~200ms -- captured in a screenshot as two lines of
   doubled text in one 30px slot. Sequencing is done in JS instead of with
   transition-delay: a delayed visibility transition froze the computed opacity
   mid-fade (measured 0.4 on both items, never settling) on this page. */
.tkick{position:absolute;inset:0;display:flex;align-items:center;gap:7px;padding:0 15px;
  white-space:nowrap;color:#c2cdda;font-size:11.5px;opacity:0;pointer-events:none;
  transform:translateY(7px);transition:opacity .18s ease,transform .18s ease}
/* .past dims a headline whose event already printed. That was safe for a marquee
   (all lines visible at once) but the rotator shows ONE line at a time, and the
   first two entries were already past -- so the visible headline sat at opacity
   0.4 and two items appeared to be on screen at once. Dimming belongs to the
   panel list, not to the rotating slot; the countdown already says "sudah rilis". */
.tkick.on{opacity:1;transform:none}
.tkick .tkin{display:flex;align-items:center;gap:7px;min-width:0;overflow:hidden}
.tkick b{color:#fff;font-weight:600}
.tkick .when{font-variant-numeric:tabular-nums;color:#7e8fa3;font-size:10.5px}
.tkick .imp{width:5px;height:5px;border-radius:50%;flex:0 0 auto}
.tkick.hi .imp{background:#ff5d6c;box-shadow:0 0 7px rgba(255,93,108,.85)}
.tkick.md .imp{background:#e8b23a}
.tkick.lo .imp{background:#5d7186}
/* No .tkick.past rule here on purpose. `.tkick.past{opacity:.4}` has the same
   specificity as `.tkick.on{opacity:1}` and was declared later, so it won: the
   live headline of an already-printed event rendered at 40% and, together with
   its neighbour, looked like two overlapping lines. In the rotator the countdown
   label ("sudah rilis") carries the past state; the slot itself stays solid. */
.tkick .ctry{font-size:9px;letter-spacing:.6px;color:#6f8299;
  border:1px solid rgba(255,255,255,.11);border-radius:4px;padding:1px 4px}
.tkick .fc{color:#8ea3b8;font-size:10.5px}
@media(prefers-reduced-motion:reduce){
  .ticktrack{animation:none}
  .tickwrap{overflow-x:auto}
}
/* Phone layout: the ribbon is unusable under ~560px (label + item wider than the
   screen), so the bar becomes a single tappable row and the details move into
   the panel. Same data, honest form factor -- not a hidden feature. */
@media(max-width:560px){
  /* Phone: the label owns the top row and the headline sits UNDER it on a second
     row. Side-by-side does not fit at 390px -- the label alone took half the
     width -- and stacking keeps the full headline readable instead of truncating
     it to a few words. */
  .ticker{min-height:0;flex-direction:column;align-items:stretch}
  .tickwrap{display:block;height:30px;flex:0 0 auto;
    border-top:1px solid rgba(255,255,255,.055)}
  .tkick{height:30px;font-size:11px;padding:0 12px;gap:6px}
  /* 453px of content in a 336px slot: something has to go. Forecast/previous is
     the least useful of the six fields when deciding "should I care about the
     next print", and it is already in the panel. Everything else stays. */
  .tkick .fc{display:none}
  .tkick .tkin{flex:1 1 auto}
  .tkick .when{font-size:10px}
  /* One headline (SNB Monetary Policy Assessment) still overflows by 61px on a
     390px screen. Let the title ellipsis rather than clipping the countdown --
     the countdown is the actionable half. */
  .tkick .tkin b{flex:1 1 auto;min-width:0;overflow:hidden;text-overflow:ellipsis;
    white-space:nowrap}
  .tkick .cd{flex:0 0 auto}
  .ticklab{flex:0 0 auto;border-right:0;border-radius:11px 11px 0 0;
    justify-content:flex-start;padding:9px 12px;font-size:10px;gap:7px;min-width:0}
  .ticklab .lbtxt{flex:0 0 auto}
  .ticklab .lbdate{display:none}
  .ticklab .chev{margin-left:auto;font-size:9px}
  .ticker:not(.open) .ticklab .chev{margin-left:auto}
  .tpanel{max-height:min(58vh,380px);margin-top:4px}
  .tpb{font-size:11.5px}
  .tprow{gap:6px}
}
/* Mobile: the panel must anchor to the VIEWPORT, not the button. Measured on a
   390x844 viewport: the bar sits at y=595, so a dropdown opened downward ends at
   1014 -- 170px past the bottom edge, leaving 5 of 14 rows unreachable. A bottom
   sheet keeps every row inside the screen no matter where the page is scrolled. */
@media(max-width:560px){
  .tpanel{position:fixed;top:auto;bottom:0;left:0;right:0;margin:0;
    max-height:min(72vh,560px);border-radius:16px 16px 0 0;border-bottom:0;
    padding:0 0 calc(12px + env(safe-area-inset-bottom,0px));
    box-shadow:0 -18px 48px -12px rgba(0,0,0,.9);
    animation:tpsheet .22s cubic-bezier(.2,.8,.2,1)}
  .tpanel:before{content:"";display:block;width:38px;height:4px;border-radius:2px;
    background:rgba(255,255,255,.2);margin:7px auto 7px;flex:0 0 auto}
  .tpi{padding:6px 14px}
  /* A long event title ("SNB Monetary Policy Assessment") used to push the
     countdown onto a second line, where it left-aligned under the timestamp and
     read as if it belonged to the date column. Keep it right-aligned instead. */
  .tpl{margin-left:auto;white-space:nowrap;flex:0 0 auto}
  .tpi.hi .tpl{color:#ffaab2}
  /* One line for the countdown, but the title may wrap inside its own column.
     `flex:1 1 0` makes the title take only the leftover width, so a long title
     grows the row downward while the countdown stays right-aligned on the first
     line. Ellipsis was worse: it hid "SNB Monetary Policy Assessment" entirely
     behind "SNB Monetary Policy Assess…". */
  .tprow{flex-wrap:nowrap;align-items:baseline}
  .tpb{flex:1 1 0;min-width:0;white-space:normal;overflow-wrap:break-word;display:block}
}
@keyframes tpsheet{from{transform:translateY(18px);opacity:.55}
  to{transform:none;opacity:1}}
/* Scrim behind the sheet: makes the sheet read as a layer instead of a floating
   box, and gives an obvious tap target to dismiss. */
.tpbd{position:fixed;inset:0;background:rgba(4,7,11,.62);z-index:59;display:none;
  backdrop-filter:blur(2px);-webkit-backdrop-filter:blur(2px)}
.tpbd.on{display:block}
@media(min-width:561px){
  /* desktop keeps the ribbon; the panel is opt-in via the label */
  .ticklab .chev{margin-left:1px}
}
.herofoot.note{margin-top:7px;font-size:10.5px;color:#66717f;
  line-height:1.45;max-width:520px}
.sp{display:block;width:100%;height:112px;margin-top:12px}
/* ── kpi ── */
.grid{display:grid;grid-template-columns:repeat(auto-fit,minmax(150px,1fr));gap:9px;
  margin-bottom:14px}
.kv{position:relative;overflow:hidden;background:var(--panel);
  border:1px solid var(--line);border-radius:12px;padding:11px 12px;
  box-shadow:inset 0 1px 0 rgba(255,255,255,.04)}
.kv:before{content:"";position:absolute;left:0;top:0;bottom:0;width:2px;
  background:var(--bar,var(--acc));opacity:.85}
.kv .k{color:var(--dim);font-size:10px;text-transform:uppercase;letter-spacing:.9px}
.kv .v{font-size:19px;font-weight:700;letter-spacing:-.4px;margin-top:3px}
/* Winrate + KPI used to be two separate blocks with a dead gap between them.
   They answer the same question ("how is this doing?"), so they share one panel:
   the ring on top, the six numbers below as a divided strip. Fewer edges, less
   empty space, and the eye reads it as one block instead of two cards. */
/* Stats sit BESIDE the hero, not under it: both answer "how am I doing?", so
   they belong in one band. Stacked, the stats pushed the chart down a full
   panel height; side by side the band stays ~1 screen and the chart keeps the
   first screen. Falls back to stacked below 1080px where there is no width
   to share. */
.topwrap{display:block;margin-bottom:0}
@media(min-width:1080px){
  .topwrap{display:grid;grid-template-columns:minmax(0,1fr) clamp(390px,35vw,520px);
    gap:11px;align-items:stretch;margin-bottom:11px}
  .topwrap>.hero{margin-bottom:0;height:100%}
  .topwrap>.statpanel{margin-bottom:0;display:flex;flex-direction:column;
    justify-content:center}
}
.statpanel{background:var(--panel);border:1px solid var(--line);border-radius:14px;
  margin-bottom:14px;overflow:hidden}
.sptop{display:flex;align-items:center;gap:13px;padding:14px}
.ringwrap{display:flex;align-items:center;gap:13px;margin-bottom:14px;
  background:var(--panel);border:1px solid var(--line);border-radius:14px;padding:14px}
.spkpi{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));
  border-top:1px solid var(--line);background:rgba(255,255,255,.012)}
.kvi{position:relative;padding:9px 10px 10px;min-width:0;
  border-top:1px solid rgba(255,255,255,.045)}
.kvi:nth-child(-n+3){border-top:0}
.kvi:not(:nth-child(3n+1)){border-left:1px solid var(--line)}
.kvi:before{content:"";position:absolute;left:0;top:0;right:0;height:2px;
  background:var(--bar,var(--acc));opacity:.85}
.kvi .k{display:block;color:var(--dim);font-size:9.5px;text-transform:uppercase;
  letter-spacing:.85px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.kvi .v{display:block;font-size:16px;font-weight:700;letter-spacing:-.3px;margin-top:3px}
.ring{width:74px;height:74px;border-radius:50%;flex:0 0 auto;
  background:conic-gradient(var(--pos) calc(var(--p) * 1%),rgba(255,255,255,.07) 0);
  display:grid;place-items:center;position:relative}
.ring:after{content:"";position:absolute;inset:7px;border-radius:50%;background:#0b1017}
.ringin{position:relative;z-index:1;text-align:center;line-height:1.1}
.ringin b{font-size:18px;display:block;letter-spacing:-.5px}
.ringin span{font-size:9px;color:var(--dim);text-transform:uppercase;letter-spacing:.7px}
/* The % keeps the label size while the number grows a decimal: at 18px inside a
   ~58px ring, "47,8%" plus a full-size sign overflows the circle. */
.ringin b .pct{font-size:11px;letter-spacing:0;display:inline;color:inherit;
  text-transform:none;opacity:.8}
.ringtxt{font-size:12.5px;color:var(--dim)}

/* ── cards ── */
.card{background:var(--panel);border:1px solid var(--line);border-radius:14px;
  padding:14px;margin-bottom:13px;box-shadow:inset 0 1px 0 rgba(255,255,255,.04);
  transition:border-color .2s,transform .2s}
.card:hover{border-color:rgba(255,255,255,.14)}
h2{font-size:11.5px;text-transform:uppercase;letter-spacing:1.1px;color:#cfdae6;
  margin:0 0 11px;font-weight:700;display:flex;align-items:center;gap:8px}
h2:before{content:"";width:3px;height:12px;border-radius:2px;
  background:linear-gradient(180deg,var(--acc),var(--violet))}
h2 .cnt{margin-left:auto;font-size:11px;font-weight:600;color:var(--dim);
  letter-spacing:.3px;text-transform:none}

/* ── tables ── */
.wrap{overflow-x:auto;-webkit-overflow-scrolling:touch;margin:0 -2px}
table{width:100%;border-collapse:collapse;font-size:12.5px;min-width:100%}
th{text-align:left;color:var(--dim2);font-weight:600;font-size:9.5px;
  text-transform:uppercase;letter-spacing:.8px;padding:5px 7px;
  border-bottom:1px solid rgba(255,255,255,.13);white-space:nowrap}
th.num{text-align:right}
td{padding:7px;border-bottom:1px solid rgba(255,255,255,.045);vertical-align:middle}
tbody tr:hover,tr:hover{background:rgba(255,255,255,.022)}
tr:last-child td{border-bottom:0}
.sym{font-weight:700;white-space:nowrap;letter-spacing:-.2px}
.num{text-align:right;font-variant-numeric:tabular-nums;white-space:nowrap}
.dim2{color:var(--dim2);font-size:11.5px}
.ev{font-size:11px;line-height:1.4;max-width:290px}
.up{color:var(--pos)}.down{color:var(--neg)}.warnc{color:var(--gold)}
.pill{display:inline-block;font-size:9.5px;font-weight:700;letter-spacing:.6px;
  padding:2px 7px;border-radius:5px;white-space:nowrap}
.pill.up{color:#8bf0c8;background:rgba(46,230,161,.13);border:1px solid rgba(46,230,161,.3)}
.pill.down{color:#ffb0b6;background:rgba(255,95,109,.13);border:1px solid rgba(255,95,109,.3)}
.chip{display:inline-block;font-size:10px;font-weight:650;padding:1px 6px;
  border-radius:5px;background:rgba(255,255,255,.055);
  border:1px solid var(--line);color:#c3cedb}
.chip.up{color:#8bf0c8;border-color:rgba(46,230,161,.3);background:rgba(46,230,161,.1)}
.chip.down{color:#ffb0b6;border-color:rgba(255,95,109,.3);background:rgba(255,95,109,.1)}
.badge{display:inline-block;font-weight:700;font-size:11.5px;padding:2px 7px;
  border-radius:6px;font-variant-numeric:tabular-nums}
.badge.up{color:#8bf0c8;background:rgba(46,230,161,.12);border:1px solid rgba(46,230,161,.26)}
.badge.down{color:#ffb0b6;background:rgba(255,95,109,.12);border:1px solid rgba(255,95,109,.26)}

/* ── cause bars ── */
.barrow{display:grid;grid-template-columns:132px 1fr 30px 62px;
  align-items:center;gap:9px;margin-bottom:6px}
.barlbl{font-size:11px;font-weight:600;text-align:right;white-space:nowrap;
  overflow:hidden;text-overflow:ellipsis}
.bartrack{height:9px;border-radius:6px;background:rgba(255,255,255,.055);overflow:hidden}
.barfill{display:block;height:100%;border-radius:6px;
  animation:grow .7s cubic-bezier(.3,1,.4,1) both}
@keyframes grow{from{width:0}}
.barnum{font-size:11.5px;font-weight:700;text-align:right;color:#cdd8e4}
.barr{font-size:10.5px;font-weight:600;text-align:right;
  font-variant-numeric:tabular-nums;opacity:.95}

/* Numbers inside prose. Body text is muted and long; a bold, brighter numeral
   is what makes the measured fact readable before the sentence is. */
.fbody b.dnum,.ftitle b.dnum,.dim2 b.dnum{color:#eaf2fa;font-weight:700;
  font-variant-numeric:tabular-nums}
/* ── findings ── */
.finding{position:relative;border-left:2px solid var(--acc);padding:9px 0 9px 12px;
  margin-bottom:11px}
.finding:last-child{margin-bottom:0}
.finding:before{content:"";position:absolute;left:-2px;top:9px;width:2px;height:16px;
  background:var(--violet);border-radius:2px}
.fh{display:flex;align-items:center;gap:8px;margin-bottom:4px;flex-wrap:wrap}
.ftag{font-size:9.5px;text-transform:uppercase;letter-spacing:.7px;font-weight:700;
  color:#9fe9ff;border:1px solid rgba(55,213,255,.32);border-radius:5px;padding:1px 6px;
  background:rgba(55,213,255,.09)}
.fdate{font-size:10.5px;color:var(--dim2)}
.ftitle{font-weight:650;font-size:13.5px;margin-bottom:3px;line-height:1.4}
.fbody{color:#a9b6c4;font-size:12.5px;line-height:1.5}

/* ── tabs ── */
.tabs{display:flex;gap:6px;margin:2px 0 14px;padding:4px;border-radius:12px;
  background:rgba(255,255,255,.035);border:1px solid var(--line);
  position:sticky;top:6px;z-index:30;backdrop-filter:blur(12px)}
.tab{flex:1;appearance:none;border:0;background:transparent;color:var(--dim);
  font:inherit;font-size:12.5px;font-weight:650;padding:8px 10px;border-radius:9px;
  cursor:pointer;transition:.16s;letter-spacing:.2px}
.tab:hover{color:var(--tx);background:rgba(255,255,255,.05)}
.tab.on{color:#04121a;background:linear-gradient(120deg,var(--acc),#7ce0ff);
  box-shadow:0 6px 18px -8px rgba(55,213,255,.8)}


/* ── macro news rail (replaces the old iframe chart frame) ── */
.news{display:flex;flex-direction:column}
.ntrack{position:relative;min-height:178px}
.nslide{position:absolute;inset:0;display:grid;grid-template-columns:96px minmax(0,1fr);
  grid-template-rows:auto auto 1fr auto;column-gap:11px;row-gap:5px;
  align-content:start;padding:11px 12px;border-radius:12px;text-decoration:none;
  opacity:0;visibility:hidden;transform:translateY(6px);
  background:linear-gradient(150deg,rgba(55,213,255,.07),rgba(255,255,255,.02));
  border:1px solid rgba(255,255,255,.09);
  transition:opacity .22s ease,transform .22s ease,visibility .22s}
/* A slide without an image keeps the text readable by spanning both columns:
   CNBC's RSS carries no thumbnail, and a 96px empty gutter would look broken. */
.nslide.nothumb{grid-template-columns:minmax(0,1fr)}
.nslide.nothumb>*{grid-column:1}
.nthumb{grid-column:1;grid-row:1 / span 4;align-self:start;display:block;
  width:96px;height:96px;border-radius:9px;overflow:hidden;
  background:rgba(255,255,255,.05);border:1px solid rgba(255,255,255,.07)}
.nthumb img{display:block;width:100%;height:100%;object-fit:cover}
.nslide.on{opacity:1;visibility:visible;transform:none}
.nslide:hover{border-color:rgba(55,213,255,.45)}
.ntop{display:flex;justify-content:space-between;align-items:center;gap:8px;
  grid-column:2;min-width:0}
.nsrc{font-size:9.5px;font-weight:800;letter-spacing:.7px;text-transform:uppercase;
  color:#8ea6bd;background:rgba(255,255,255,.06);border-radius:4px;padding:1px 5px}
.nwhen{font-size:10px;color:#7e8fa3;font-variant-numeric:tabular-nums;flex:0 0 auto}
.nttl{grid-column:2;font-size:13px;line-height:1.4;font-weight:650;color:#eaf2fa;
  display:-webkit-box;-webkit-line-clamp:3;-webkit-box-orient:vertical;overflow:hidden}
.ndesc{grid-column:2;font-size:11px;line-height:1.45;color:#9fb0c2;
  display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
.ncta{grid-column:2;font-size:10.5px;font-weight:650;color:#7ce0ff;margin-top:auto}
.nnav{display:flex;align-items:center;justify-content:space-between;gap:8px;margin-top:9px}
.nbtn{width:26px;height:26px;border-radius:8px;border:1px solid var(--line);
  background:rgba(255,255,255,.04);color:#c3cedb;font-size:15px;line-height:1;
  cursor:pointer;flex:0 0 auto}
.nbtn:hover{border-color:rgba(55,213,255,.45);color:#dff7ff}
.ndots{display:flex;gap:5px;align-items:center;justify-content:center;flex:1;min-width:0;flex-wrap:wrap}
.ndot{width:6px;height:6px;padding:0;border-radius:50%;border:0;cursor:pointer;
  background:rgba(255,255,255,.16)}
.ndot.on{background:var(--acc);box-shadow:0 0 0 3px rgba(55,213,255,.16)}
.nmeta{font-size:9.5px;color:#63707f;margin-top:7px;line-height:1.5}
@media(max-width:560px){
  /* 232px, not 214: with a 3-line title the description (clamped to 2 lines)
     still needed 22px more and was clipped inside the slide. */
  .ntrack{min-height:232px}
  .nttl{font-size:12.5px}
  .nslide{grid-template-columns:78px minmax(0,1fr);column-gap:9px}
  .nthumb{width:78px;height:78px}
  /* On a phone the thumb and the text both need the width, so the description
     is the first thing to go -- the headline and the source link carry the
     story, and a half-sliced line reads worse than none. */
  .ndesc{display:none}
}
@media(prefers-reduced-motion:reduce){
  .nslide{transition:none}
}
/* ── table toolbar + paging ── */
.tblbar{display:flex;gap:8px;align-items:center;margin-bottom:9px;flex-wrap:wrap}
.q{flex:1 1 150px;min-width:120px;background:rgba(255,255,255,.045);border:1px solid var(--line);
  border-radius:8px;padding:6px 10px;color:var(--tx);font:inherit;font-size:12px;outline:none}
.q:focus{border-color:rgba(55,213,255,.5);background:rgba(55,213,255,.06)}
.q::placeholder{color:#5d6a79}
.pginfo{font-size:10.5px;color:var(--dim2);white-space:nowrap}
.pg{display:flex;gap:4px;align-items:center;margin-top:10px;flex-wrap:wrap;justify-content:center}
.pgb{appearance:none;border:1px solid var(--line);background:rgba(255,255,255,.045);
  color:#c3cedb;font:inherit;font-size:11px;font-weight:650;min-width:27px;height:26px;
  border-radius:7px;cursor:pointer;padding:0 6px;transition:.14s}
.pgb:hover:not(.dis):not(.on){border-color:rgba(55,213,255,.45);color:#dff7ff}
.pgb.on{background:linear-gradient(120deg,var(--acc),#7ce0ff);color:#04121a;border-color:transparent}
.pgb.dis{opacity:.3;cursor:default}
.pgdots{color:var(--dim2);font-size:11px;padding:0 2px}

/* ── scrollable table with sticky head ── */
.scrollbox{max-height:430px;overflow:auto;-webkit-overflow-scrolling:touch;
  border:1px solid rgba(255,255,255,.05);border-radius:10px}
/* The 640px floor exists for the position table (8 columns of prices). The
   hourly log has 8 short columns and fits a narrow card, so a blanket floor
   forced it to scroll sideways for no reason. Floor only the tables that
   actually need the width. */
.scrollbox table{min-width:0}
.scrollbox table.wide{min-width:640px}
.scrollbox thead th{position:sticky;top:0;z-index:2;background:#0d131b;
  border-bottom:1px solid rgba(255,255,255,.13)}
.scrollbox tbody tr:last-child td{border-bottom:0}
/* The hourly log's first cell is a "10-12 16:00" stamp; without nowrap the
   space splits it into three stacked lines and triples every row height. */
#tb-hourly td:first-child,#tbody-hourly td:first-child{white-space:nowrap}
/* Eight columns on a 390px screen: default cell padding pushes the last one
   (Δ USD) past the card edge and slices it mid-number. Tighten this table only,
   rather than making the whole log scroll sideways for a 8-char delta. */
#box-hourly td,#box-hourly th{padding-left:3px;padding-right:3px;font-size:11.5px}
#box-hourly td:first-child,#box-hourly th:first-child{padding-left:7px;font-size:11px}
#box-hourly td:last-child,#box-hourly th:last-child{padding-right:7px}
/* Return is derivable from Equity and its own column costs 68px, which is what
   pushed Δ off-screen on a 390px phone. Hide it below 560px: nothing is lost,
   the equity column already carries the number it comes from. */
@media(max-width:560px){
  #box-hourly th:last-child,#box-hourly td:last-child{display:none}
}

@media(max-width:560px){
  .tabs{top:2px}
  .tab{font-size:11.5px;padding:7px 6px}
  .scrollbox{max-height:60vh}
}

/* ── warn ── */
.warn{background:linear-gradient(120deg,rgba(255,180,84,.11),rgba(255,95,109,.06));
  border-color:rgba(255,180,84,.3);color:#ffd49b;font-size:12px;line-height:1.55}
.warn b{color:#ffb454;letter-spacing:.4px}

.live{color:var(--acc);font-variant-numeric:tabular-nums;font-weight:650}
#livestamp{color:var(--acc);font-weight:600}
.foot{color:var(--dim2);font-size:11px;text-align:center;margin-top:18px;line-height:1.6}
@media(max-width:560px){
  .eqnum{font-size:32px}
  .barrow{grid-template-columns:96px 1fr 24px 56px;gap:6px}
  .barlbl,.barnum{font-size:10px}
  .ev{max-width:none}
}

/* ══ responsive fill: full width + 2-col overview on wide screens ══ */
.col1,.col2{min-width:0}
.pane.grid2{display:grid;gap:13px;align-items:start}
.pane[hidden]{display:none !important}
@media(min-width:1080px){
  /* compact horizontal hero so the chart gets the screen */
  /* Five stacked blocks, five real rows. They used to share one "eq" area and be
     pushed apart with magic margins (5/15/47/76px); at 1440 the equity number
     ended at y=137 while the pill row started at y=125, so the pills drew over
     the number. Distinct grid areas cannot overlap at any width -- the row
     heights come from the content instead of from guessed offsets. */
  /* Explicit gaps, not one blanket gap: the header wants air below it, the
     "EQUITY" label wants to sit close to its own number, and the number wants
     air before the chips. A single `gap` value cannot express that, which is
     why the rows read as cramped at 2px everywhere. */
  .hero{display:flex;flex-direction:column;justify-content:center;
    padding:18px 18px;margin-bottom:11px}
  .hrow{position:relative;margin-bottom:18px}
  .eqlabel{font-size:10px;margin:0 0 4px}
  .eq{margin:0 0 16px}
  .split{margin-top:0}
  .eqnum{font-size:33px}
  .bandnote{font-size:10.5px;line-height:1.6;color:var(--dim);
    padding:0 3px 13px;max-width:none}
  .pane.grid2{grid-template-columns:minmax(0,1.12fr) minmax(0,1fr)}
  /* chart column sticks and fills the screen while the right column scrolls */
  .pane.grid2 .col1{position:sticky;top:56px;align-self:start}
  .pane.grid2 .col1 .card{margin-bottom:0}
  .pane.grid2 .col1 h2{margin-bottom:8px}
}
@media(min-width:1080px){ .pane.grid2 .col2{display:grid;grid-template-columns:minmax(0,1fr);gap:13px;align-content:start} }
.pane.grid2 .col1>*,.pane.grid2 .col2>*{min-width:0;max-width:100%}
.pane.grid2 table{width:100%}
.ringwrap{min-width:0}
.grid{min-width:0}
</style></head><body>

<div class="topwrap">
<div class="hero">
  <div class="hrow">
    <div class="brand">
      <span class="dot"></span>
      <div>
        <h1>Paper Trade — Clea</h1>
        <div class="tagline">Sinyal scanner 1H · ledger v2 · diuji, belum dipercaya</div>
      </div>
    </div>
    <a class="btn" href="./setup.html">Setup chart →</a>
    <a class="btn" href="./tv.html">Chart TV →</a>
    <a class="btn" href="./setups.html">Arsip setup →</a>
    <a class="btn" href="./bingx.html">BingX live →</a>
  </div>

  <div class="eqlabel">Equity</div>
  <div class="eq">
    <span class="eqnum">@@EQ@@</span>
    <span class="chipret" style="color:@@RETCOL@@">@@RETSIGN@@@@RET@@%</span>
  </div>
  <div class="split">
    <span class="spt">Modal awal <b>@@START@@ USD</b></span>
    <span class="spt">Dari trade tertutup <b class="@@CLS@@">@@USDCL@@ USD</b></span>
    <span class="spt">Belum dikunci (R berjalan) <b class="@@DLTC@@"><span id="eq_live_delta">—</span> USD</b></span>
  </div>
  <div class="split">
    <span class="spt">Terkunci dari posisi terbuka <b class="@@OPN@@">@@USDOP@@ USD</b></span>
  </div>
  <div class="eqwrap">
    <button class="eqbtn" type="button" id="eqbtn" aria-expanded="false"
            aria-controls="eqpop" title="Cara equity dihitung">
      <span class="qi">i</span>Cara hitungnya
    </button>
    <div class="eqpop" id="eqpop" role="region" aria-label="Cara equity dihitung" hidden>
      Equity = <b>modal awal</b> + <b>yang sudah dikunci</b> dari trade tertutup
      dan dari potongan @@NO@@ posisi yang masih terbuka (@@USDOP@@ USD itu
      bagiannya). Sisa posisi yang belum ditutup belum dihitung — jadi angka ini
      bisa turun kalau harga berbalik, bukan cuma naik.
    </div>
  </div>
  @@QUIETBAR@@
</div>
<div class="statpanel">
  <div class="sptop">
    <div class="ring" style="--p:@@WINPCT@@">
      <div class="ringin"><b>@@WIN@@<span class="pct">%</span></b><span>persentase menang</span></div>
    </div>
    <div class="ringtxt">
      <!-- The ring is a SUBSET stat: v2 only, not every closed trade (v3 is a
           shadow book, the nulls are legacy). Without the count a reader takes
           47% as "of everything" and cannot tell the basis. Stated once, small,
           in the same muted colour as the rest of this block. -->
      <span style="font-size:11px">persentase menang dari <b>@@NTRADE@@</b> trade v2 tertutup</span><br>
      Rasio untung-rugi <b style="color:var(--tx)">@@PF@@</b> ·
      rata-rata menang <b class="up">@@AW@@</b> ·
      rata-rata kalah <b class="down">@@AL@@</b><br>
      <span style="font-size:11px">Harga live: <span id="livestamp">memuat…</span> ·
      auto-refresh 60 detik</span>
    </div>
  </div>
  <div class="spkpi">
    <div class="kvi" style="--bar:var(--acc)"><span class="k">Trade v2</span><span class="v">@@N@@</span></div>
    <div class="kvi" style="--bar:@@RETCOL@@"><span class="k">Total R</span><span class="v @@RCLS@@">@@TOTR@@</span></div>
    <div class="kvi" style="--bar:var(--pos)"><span class="k">Terbuka</span><span class="v">@@NO@@</span></div>
    <div class="kvi" style="--bar:var(--violet)"><span class="k">Leg terealisasi</span><span class="v">@@NLEG@@</span></div>
    <div class="kvi" style="--bar:var(--gold)"><span class="k">Pair diskor</span><span class="v">@@NPAIR@@</span></div>
    <div class="kvi" style="--bar:@@EXPOC@@"><span class="k">Risiko terbuka</span><span class="v @@EXPOC@@">@@EXPO@@%</span></div>
  </div>
</div>
</div>
@@TICKER@@
<div class="pills">
  <span class="dpill" title="Angka ini dari sinyal yang masih diuji, bukan rekomendasi">
    <span class="dotw"></span>
    <span class="dtx"><b>Belum terbukti.</b> <span class="dash">—</span>
    @@N@@ trade v2 masih berkorelasi: satu scan = satu batch searah, jadi
    bukan @@N@@ bukti independen.</span>
  </span>
</div>

<div class="tabs" role="tablist">
  <button class="tab on" data-pane="ringkas" role="tab" aria-selected="true">Ringkas</button>
  <button class="tab" data-pane="teknis" role="tab" aria-selected="false">Teknis</button>
</div>

<div id="pane-ringkas" class="pane grid2">
<div class="col1">
<div class="card">
  <h2>Berita &amp; laporan <span class="cnt">sumber media · auto</span></h2>
  @@NEWSRAIL@@
</div>
</div>

<div class="col2">


<div class="card">
  <h2>Posisi terbuka <span class="cnt">@@NO@@ posisi</span></h2>
  <div class="tblbar"><input class="q" data-for="open" placeholder="Cari pair…" autocomplete="off"><span class="pginfo" id="info-open"></span></div><div class="scrollbox" id="box-open"><table class="wide">
    <thead><tr><th>Simbol</th><th>Arah</th><th>Entry</th><th>Stop loss</th><th>Target 1</th>
        <th>Harga</th><th>R berjalan</th><th>Buka</th><th>Terkunci</th><th>Status</th></tr></thead><tbody id="tb-open">
    @@OPENROWS@@
  </tbody></table></div><div class="pg" id="pg-open"></div>
</div>

<div class="card">
  <h2>Laporan makro <span class="cnt">@@NRES@@ rilis high-impact</span></h2>
  <div class="mlead" style="display:block;margin:0 0 7px">Hasil rilis · aktual dibanding perkiraan</div>
  @@MACROPILLS@@
</div>

<div class="card">
  <h2>Log per jam <span class="cnt">@@NHOUR@@ entri · langsung dari mesin</span></h2>
  <div class="tblbar"><input class="q" data-for="hourly" placeholder="Cari tanggal…" autocomplete="off"><span class="pginfo" id="info-hourly"></span></div><div class="scrollbox" id="box-hourly"><table>
    <thead><tr><th>Jam</th><th class="num">Pair</th><th class="num">V2</th>
        <th class="num">V3</th><th class="num">Buka</th><th class="num">Equity</th>
        <th class="num">Selisih dolar</th><th class="num">Imbal hasil</th></tr></thead><tbody id="tb-hourly">
    @@HROWS@@
  </tbody></table></div><div class="pg" id="pg-hourly"></div>
</div>

<div class="card">
  <h2>Riwayat trading <span class="cnt">@@NCLOSED@@ trade tertutup</span></h2>
  <div class="tblbar"><input class="q" data-for="closed" placeholder="Cari pair / hasil…" autocomplete="off"><span class="pginfo" id="info-closed"></span></div><div class="scrollbox" id="box-closed"><table class="wide">
    <thead><tr><th>Simbol</th><th>Arah</th><th>Keluar</th><th>Entry</th><th>R</th>
        <th>Dolar</th><th>Sumber</th></tr></thead><tbody id="tb-closed">
    @@CLOSEDROWS@@
  </tbody></table></div><div class="pg" id="pg-closed"></div>
</div>
</div>
</div>

<div id="pane-teknis" class="pane" hidden>

<div class="card">
  <h2>v2 dibanding v3 — perubahan dari evaluasi</h2>
  <div class="dim2" style="font-size:11.5px;margin-bottom:11px">
    v2 = geometri lama (target 1 ≈ 1,9R, stop ≈ 0,7 × rentang gerak rata-rata). v3 = target 1 sebesar 1,0R dan stop 0,9 × rentang gerak rata-rata,
    keduanya diambil dari 91 trade tertutup. Dua buku terpisah, mesin sama —
    supaya bisa dibandingkan, bukan dirata-rata.
  </div>
  <div class="wrap"><table>
    <tr><th></th><th class="num">v2</th><th class="num">v3</th><th>Bedanya</th></tr>
    <tr><td class="dim2">Target 1 yang dipasang</td><td class="num">≈1,92R</td>
        <td class="num up">1,00R</td><td class="dim2">median pergerakan menguntungkan sebelum stop cuma 0,48R</td></tr>
    <tr><td class="dim2">Stop</td><td class="num">≈0,72 × rentang rata-rata</td>
        <td class="num up">0,9 × rentang rata-rata</td><td class="dim2">88% stop v2 di bawah satu rentang rata-rata</td></tr>
    <tr><td class="dim2">Trade tertutup</td><td class="num">@@N@@</td>
        <td class="num">@@N3@@</td><td class="dim2">v3 baru mulai</td></tr>
    <tr><td class="dim2">Total R</td><td class="num @@RCLS@@">@@TOTR@@</td>
        <td class="num @@R3CLS@@">@@TOTR3@@</td><td class="dim2">belum sebanding</td></tr>
    <tr><td class="dim2">Posisi terbuka</td><td class="num">@@NOV2@@</td>
        <td class="num">@@NOV3@@</td><td class="dim2">v3 bayangan, uang kertas</td></tr>
  </table></div>
  <div class="warn" style="margin-top:11px;border-radius:9px;padding:9px 11px">
    @@V3NOTE@@
  </div>
</div>

<div class="card">
  <h2>Fibonacci — saringan lokasi entri</h2>
  <div class="dim2" style="font-size:11.5px;margin-bottom:11px">
    Aktif hanya kalau harga sudah menembus struktur (BOS atau CHoCH) searah trade.
    Leg impulsif diukur dari swing asal ke titik tembus, lalu zona entri dicek
    berada di retracement berapa. Zona di 0,5–0,786 = golden pocket.
    Di atas 0,5 = mengejar breakout; di bawah 0,786 = struktur terlalu rusak.
  </div>
  <div class="wrap"><table>
    <tr><th>@@FIBHEAD@@</th><th class="num">Jumlah</th><th class="num">Menang</th><th class="num">R</th></tr>
    @@FIBROWS@@
  </table></div>
  <div class="dim2" style="margin-top:10px;font-size:11.5px">@@FIBNOTE@@</div>
</div>

<div class="card">
  <h2>Sebab tiap SL <span class="cnt">otomatis, bukan manual</span></h2>
  <div class="dim2" style="font-size:11px;margin-bottom:11px">
    Ditulis oleh tick yang sama saat posisi ditutup. @@PMSUM@@
  </div>
  @@PMBARS@@
</div>

<div class="card">
  <h2>Evaluasi tiap SL</h2>
  <div class="tblbar"><input class="q" data-for="pm" placeholder="Cari sebab…" autocomplete="off"><span class="pginfo" id="info-pm"></span></div><div class="scrollbox" id="box-pm"><table class="wide">
    <thead><tr><th>Tutup</th><th>Pair</th><th>Arah</th><th>Hasil</th><th>Sebab</th>
        <th>Bukti</th></tr></thead><tbody id="tb-pm">
    @@PMROWS@@
  </tbody></table></div><div class="pg" id="pg-pm"></div>
</div>

<div class="card">
  <h2>Sinyal terakhir <span class="cnt">@@FGEN@@</span></h2>
  <div style="margin-bottom:11px">
    <span class="chip">@@NSIG@@ sinyal</span>
    <span class="chip">@@NPAIR2@@ pair terbaca</span>
  </div>
  <div class="wrap"><table>
    <tr><th>Pair</th><th>Arah</th><th>Entry</th><th>Stop loss</th><th>Target 1</th><th>Dasar target</th></tr>
    @@SIGROWS@@
  </table></div>
  <div class="dim2" style="margin-top:11px;font-size:11px">Gugur: @@REJ@@</div>
</div>

<div class="card">
  <h2>Temuan &amp; hipotesis</h2>
  @@FINDCARDS@@
</div>

</div>

<div class="foot">
  Diperbarui @@NOW@@ WIB · sumber ledger v2 · harga dari BingX<br>
  Angka bergerak sendiri; halaman ini hasil render ulang tiap tick.
</div>

<script>
// Tabs, table search, paging. Plain DOM, no framework -- the page is a single
// static file rebuilt every tick, so anything stateful has to live in the URL
// hash or it is lost on the next refresh.
(function(){
  // ---- tabs. The chosen tab survives a rebuild via location.hash.
  var tabs = [].slice.call(document.querySelectorAll('.tab'));
  var panes = {ringkas: document.getElementById('pane-ringkas'),
               teknis: document.getElementById('pane-teknis')};
  function show(name){
    if (!panes[name]) name = 'ringkas';
    tabs.forEach(function(t){
      var on = t.getAttribute('data-pane') === name;
      t.classList.toggle('on', on);
      t.setAttribute('aria-selected', on ? 'true' : 'false');
    });
    Object.keys(panes).forEach(function(k){ panes[k].hidden = (k !== name); });
    if (location.hash.slice(1) !== name) history.replaceState(null, '', '#' + name);
    localStorage.setItem('clea_tab', name);
  }
  tabs.forEach(function(t){
    t.addEventListener('click', function(){ show(t.getAttribute('data-pane')); });
  });
  var start = location.hash.slice(1) || localStorage.getItem('clea_tab') || 'ringkas';
  show(start);

  // ---- paging. Rows are hidden with CSS, not removed, so the live-price
  // updater (which holds references by data-sym) keeps working on every page.
  var PER = 10;
  function make(key){
    var tb = document.getElementById('tb-' + key);
    var pg = document.getElementById('pg-' + key);
    var box = document.getElementById('box-' + key);
    var info = document.getElementById('info-' + key);
    if (!tb || !pg) return null;
    var all = [].slice.call(tb.rows);
    var state = {page: 0, rows: all, q: ''};
    function render(){
      var rows = state.rows, n = rows.length;
      var pages = Math.max(1, Math.ceil(n / PER));
      if (state.page >= pages) state.page = pages - 1;
      if (state.page < 0) state.page = 0;
      all.forEach(function(r){ r.style.display = 'none'; });
      rows.forEach(function(r, i){
        r.style.display = (i >= state.page * PER && i < (state.page + 1) * PER) ? '' : 'none';
      });
      if (info) info.textContent = n ? (n + ' baris · hal ' + (state.page + 1) + '/' + pages) : 'kosong';
      // page buttons: first, prev, window, next, last
      pg.innerHTML = '';
      if (pages <= 1) return;
      var mk = function(label, page, dis, on){
        var b = document.createElement('button');
        b.className = 'pgb' + (dis ? ' dis' : '') + (on ? ' on' : '');
        b.textContent = label;
        if (!dis && !on) b.addEventListener('click', function(){
          state.page = page; render();
          if (box && box.scrollTop) box.scrollTop = 0;
        });
        pg.appendChild(b);
      };
      mk('‹', state.page - 1, state.page === 0, false);
      var from = Math.max(0, Math.min(state.page - 2, pages - 5));
      var to = Math.min(pages, from + 5);
      if (from > 0) { mk('1', 0, false, false); if (from > 1) pg.insertAdjacentHTML('beforeend', '<span class="pgdots">…</span>'); }
      for (var i = from; i < to; i++) mk(String(i + 1), i, false, i === state.page);
      if (to < pages) { if (to < pages - 1) pg.insertAdjacentHTML('beforeend', '<span class="pgdots">…</span>'); mk(String(pages), pages - 1, false, false); }
      mk('›', state.page + 1, state.page === pages - 1, false);
    }
    return {render: render, state: state, all: all};
  }
  var pager = {};
  ['open', 'closed', 'pm', 'hourly'].forEach(function(k){
    var m = make(k);
    if (m) { pager[k] = m; m.render(); }
  });

  // ---- search box per table
  [].slice.call(document.querySelectorAll('.q')).forEach(function(inp){
    var key = inp.getAttribute('data-for');
    inp.addEventListener('input', function(){
      var p = pager[key]; if (!p) return;
      var q = inp.value.trim().toLowerCase();
      p.state.q = q;
      p.state.rows = q ? p.all.filter(function(r){
        return r.textContent.toLowerCase().indexOf(q) >= 0;
      }) : p.all;
      p.state.page = 0;
      p.render();
    });
  });

  // Typing in the search box must not be eaten by the 60s auto-reload.
  window.addEventListener('beforeunload', function(){ localStorage.setItem('clea_tab', location.hash.slice(1) || 'ringkas'); });
})();
</script>

<script>
// Live mark prices. prices.json is written on the same host by prices.py,
// so this is a same-origin read -- no CORS, no third-party proxy. BingX does
// not send Access-Control-Allow-Origin, so the browser cannot call it directly.
(function(){
  function money(v){
    if (v === null || v === undefined || isNaN(v)) return '-';
    // Built by hand rather than with a regex: this whole block is a Python
    // triple-quoted string, so a JS backslash escape here would be read by
    // Python first and either warn or arrive doubled.
    var s = Math.abs(v).toFixed(2);
    var dot = s.indexOf('.');
    var int = s.slice(0, dot), dec = s.slice(dot + 1);
    var out = '', c = 0;
    for (var k = int.length - 1; k >= 0; k--) {
      out = int.charAt(k) + out;
      if (++c % 3 === 0 && k > 0) out = '.' + out;
    }
    return (v < 0 ? '-' : '+') + out + ',' + dec;
  }
  // Same grouping, no sign: equity is a level, not a delta, and "+15.292,37"
  // reads as a gain.
  function level(v){
    var s = money(v);
    return s.charAt(0) === '+' ? s.slice(1) : s;
  }
  function fmt(v){
    if (v === null || v === undefined || isNaN(v)) return '-';
    var a = Math.abs(v);
    var d = a >= 1000 ? 2 : a >= 100 ? 3 : a >= 1 ? 4 : a >= 0.01 ? 5 : 8;
    return v.toFixed(d).replace('.', ',');
  }
  function paint(){
    fetch('./prices.json?t=' + Date.now(), {cache: 'no-store'})
      .then(function(r){ return r.ok ? r.json() : null; })
      .then(function(j){
        if (!j) return;
        var stamp = document.getElementById('livestamp');
        if (stamp) stamp.textContent = j.updated;
        // Equity is a stored field in the ledger, so between hourly rebuilds the
        // page showed an hour-old number while the rows below it had live prices.
        // Build it from the four parts that are actually displayed, so the pills
        // and the headline can never disagree: start + realized + locked + running.
        // `usd_open_base` (marks already banked from partial exits) is part of the
        // ledger's equity but was NOT part of the old live formula — that omission
        // is why the hero number fell below the sum of its own pills.
        var eq = document.querySelector('.eqnum');
        if (eq && j.eq_realized !== undefined && j.usd_open_total !== undefined) {
          var base = (j.eq_start || 10000) + j.eq_realized + (j.usd_open_base || 0);
          var live = base + j.usd_open_total;
          var dlt = j.usd_open_total;
          eq.textContent = level(live) + ' ';
          // The % chip was left at the build's value while equity moved, so the
          // two numbers on one line disagreed. Recompute it from the start
          // capital embedded in the build's own title attribute.
          var chip = document.querySelector('.chipret');
          if (chip && j.eq_start) {
            var pct = (live / j.eq_start - 1) * 100;
            chip.textContent = (pct >= 0 ? '+' : '') +
              pct.toFixed(2).replace('.', ',') + '%';
            chip.style.color = pct >= 0 ? 'var(--pos)' : 'var(--neg)';
          }
          var el = document.getElementById('eq_live_delta');
          if (el) {
            var b = el.closest('b');
            el.textContent = money(dlt);
            if (b) b.className = dlt >= 0 ? 'up' : 'down';
          }
        }
        var rows = document.querySelectorAll('tr[data-sym]');
        for (var i = 0; i < rows.length; i++) {
          var p = (j.prices || {})[rows[i].getAttribute('data-sym')];
          if (!p) continue;
          var cLast = rows[i].querySelector('[data-f="last"]');
          var cR = rows[i].querySelector('[data-f="r"]');
          if (cLast) cLast.textContent = fmt(p.last);
          if (cR) {
            cR.textContent = (p.r >= 0 ? '+' : '') + p.r.toFixed(2).replace('.', ',') + 'R';
            cR.className = 'num live' + (p.r >= 0 ? ' up' : ' down');
          }
        }
      })
      .catch(function(){});
  }
  paint();
  setInterval(paint, 60000);
})();

// Equity detail popover. The button is the only control, so it has to close on
// everything a reader would try: the button again, a click elsewhere, Escape, and
// a resize that would leave the panel hanging off screen on a rotated phone.
(function(){
  var btn = document.getElementById('eqbtn');
  var pop = document.getElementById('eqpop');
  if (!btn || !pop) return;
  function set(open){
    pop.hidden = !open;
    btn.setAttribute('aria-expanded', open ? 'true' : 'false');
  }
  btn.addEventListener('click', function(e){
    e.stopPropagation();
    set(pop.hidden);
  });
  document.addEventListener('click', function(e){
    if (!pop.hidden && !pop.contains(e.target) && e.target !== btn) set(false);
  });
  document.addEventListener('keydown', function(e){
    if (e.key === 'Escape' && !pop.hidden) { set(false); btn.focus(); }
  });
  window.addEventListener('resize', function(){ if (!pop.hidden) set(false); });
})();

// Ticker countdowns. The HTML carries the value computed at build time; this
// recomputes from data-ts so an open tab stays honest between hourly rebuilds.
// Past events dim instead of vanishing: a 02:00 print the reader just watched
// should still be visible at 02:10, greyed, not silently deleted.
(function(){
  var MONTHS = ['Jan','Feb','Mar','Apr','Mei','Jun','Jul','Agu','Sep','Okt','Nov','Des'];
  function fmtLeft(s){
    if (s < 0) return 'lewat';
    var m = Math.floor(s / 60);
    if (m < 1) return 'sekarang';
    if (m < 60) return m + ' menit';
    var h = m / 60;
    if (h < 24) return h.toFixed(1).replace('.', ',') + ' jam';
    return Math.floor(h / 24) + ' hari';
  }
  function pad(n){ return (n < 10 ? '0' : '') + n; }
  function wibStamp(ts){
    var d = new Date(ts * 1000);
    // WIB = UTC+7, fixed: no DST, so a manual shift is exact here.
    var u = new Date(d.getTime() + 7 * 3600 * 1000);
    return pad(u.getUTCDate()) + ' ' + MONTHS[u.getUTCMonth()] + ' ' +
           pad(u.getUTCHours()) + ':' + pad(u.getUTCMinutes());
  }
  function tick(){
    var now = Math.floor(Date.now() / 1000);
    var els = document.querySelectorAll('.tkick .cd');
    for (var i = 0; i < els.length; i++) {
      var el = els[i], ts = parseInt(el.getAttribute('data-ts'), 10);
      if (!ts) continue;
      var s = ts - now;
      el.textContent = s >= 0 ? (fmtLeft(s) + ' lagi') : 'sudah rilis';
      var kick = el.closest('.tkick');
      if (kick) {
        if (s < 0) kick.classList.add('past');
        else kick.classList.remove('past');
        // keep the leading date honest too, in case the tab outlives midnight
        var when = kick.querySelector('.when');
        if (when && when !== el) when.textContent = wibStamp(ts);
      }
    }
  }
  tick();
  setInterval(tick, 30000);
})();

// Headline rotator. Previously the whole feed slid sideways (marquee), which is
// unreadable at a glance -- you cannot focus a line that is already moving. Here
// exactly one headline is on screen; it is swapped every ROTATE_MS with a short
// fade/rise, then the next takes its place.
//
// Timers are stopped when the tab is hidden so a page left open overnight does
// not keep rotating in the background, and the rotation pauses while the macro
// panel is open (the user is reading the full list, not the summary line).
(function(){
  var track = document.querySelector('.ticktrack');
  if (!track) return;
  var items = track.querySelectorAll('.tkick');
  if (items.length < 2) { if (items[0]) items[0].classList.add('on'); return; }
  var ROTATE_MS = 5200;
  var FADE_MS = 190;
  var i = 0, timer = null, swap = null;
  function show(n){
    for (var k = 0; k < items.length; k++) {
      items[k].classList.toggle('on', k === n);
    }
  }
  function step(){
    i = (i + 1) % items.length;
    // Clear the stage first, then bring the next one in: without this gap the
    // two absolute items cross-fade in place and read as one doubled, unreadable
    // line (measured: two items at opacity 0.4 in the same 30px slot).
    show(-1);
    clearTimeout(swap);
    swap = setTimeout(function(){ show(i); }, FADE_MS);
  }
  function start(){
    if (timer) return;
    timer = setInterval(step, ROTATE_MS);
  }
  function stop(){
    if (timer) { clearInterval(timer); timer = null; }
  }
  show(0);
  start();
  document.addEventListener('visibilitychange', function(){
    if (document.hidden) stop(); else start();
  });
  // Panel open = user is reading the detailed list; do not shuffle underneath.
  var box = document.getElementById('ticker');
  if (box) {
    var obs = function(){ if (box.classList.contains('open')) stop(); else start(); };
    new MutationObserver(obs).observe(box, {attributes: true, attributeFilter: ['class']});
  }
})();

// Tap-to-open macro panel. The label is the only control, so it has to behave
// like one: keyboard reachable, closes on Escape, closes on outside tap, and
// reports its state via aria-expanded for screen readers.
(function(){
  var box = document.getElementById('ticker');
  var btn = document.getElementById('tickbtn');
  var bd  = document.getElementById('tpbd');
  if (!box || !btn) return;
  // On phones the panel is a bottom sheet, so the page behind it must not scroll
  // underneath -- that reads as a broken sheet and lets the sheet drift.
  var sheetMode = window.matchMedia('(max-width:560px)');
  function setOpen(v){
    box.classList.toggle('open', v);
    btn.setAttribute('aria-expanded', v ? 'true' : 'false');
    if (bd) bd.classList.toggle('on', v && sheetMode.matches);
    document.body.style.overflow = (v && sheetMode.matches) ? 'hidden' : '';
    if (v) {
      var act = box.querySelector('.tpi:not(.past)') || box.querySelector('.tpi');
      if (act && sheetMode.matches) {
        var p = document.getElementById('tp');
        if (p) p.scrollTop = Math.max(0, act.offsetTop - 34);
      }
    }
  }
  btn.addEventListener('click', function(e){
    e.stopPropagation();
    setOpen(!box.classList.contains('open'));
  });
  if (bd) bd.addEventListener('click', function(){ setOpen(false); });
  document.addEventListener('click', function(e){
    if (box.classList.contains('open') && !box.contains(e.target)) setOpen(false);
  });
  document.addEventListener('keydown', function(e){
    if (e.key === 'Escape' && box.classList.contains('open')) { setOpen(false); btn.focus(); }
  });
  // Rotating a phone or resizing past the breakpoint leaves stale locks behind.
  var relayout = function(){
    if (box.classList.contains('open')) setOpen(true); else setOpen(false);
  };
  if (sheetMode.addEventListener) sheetMode.addEventListener('change', relayout);

  // The header used to print the FETCH timestamp, which reads like "now" but
  // drifts: at 12:41 it still said 12:11 while the countdowns were live, so the
  // panel appeared to contradict itself. Show the real clock next to the data
  // time and keep both honest.
  var live = document.getElementById('tplive');
  function clock(){
    if (!live) return;
    // Force WIB (UTC+7) rather than the device clock: the countdowns are computed
    // in WIB, so a phone set to another zone would show a "now" that disagrees
    // with every countdown in the list.
    var d = new Date(Date.now() + (7*60 + (new Date().getTimezoneOffset()))*60000);
    var p = function(n){ return (n<10?'0':'')+n; };
    var now = p(d.getHours()) + ':' + p(d.getMinutes());
    var got = live.getAttribute('data-fetched') || '';
    // Only show the snapshot time when it differs from now; a matching pair is
    // noise, and two timestamps on one line do not fit at 390px.
    live.textContent = (got && got !== now) ? (now + ' WIB · data ' + got) : (now + ' WIB');
  }
  clock(); setInterval(clock, 15000);
})();

// Macro news rail. Same discipline as the ticker rotator: exactly one slide is
// visible; timers stop on a hidden tab and on hover (a reader mid-headline must
// not have it swapped away). prev/next and the dots are explicit controls so the
// rail is usable without waiting for the interval.
(function(){
  var rail = document.getElementById('news');
  if (!rail) return;
  var slides = rail.querySelectorAll('.nslide');
  if (slides.length < 2) {
    // Single story: no rotation, and no dead arrows either.
    var nav1 = rail.querySelector('.nnav');
    if (nav1) nav1.style.display = 'none';
    return;
  }
  var dots = rail.querySelectorAll('.ndot');
  var every = parseInt(rail.getAttribute('data-every'), 10) || 6000;
  var i = 0, timer = null, paused = false;
  function show(n){
    i = (n + slides.length) % slides.length;
    for (var k = 0; k < slides.length; k++) {
      var on = k === i;
      slides[k].classList.toggle('on', on);
      slides[k].setAttribute('aria-hidden', on ? 'false' : 'true');
      slides[k].setAttribute('tabindex', on ? '0' : '-1');
      if (dots[k]) dots[k].classList.toggle('on', on);
    }
  }
  function start(){
    if (timer || paused) return;
    timer = setInterval(function(){
      // Clear first, then bring the next in: stacking two visible slides made a
      // ghosted double line on the ticker, the same trap applies here.
      show(i + 1);
    }, every);
  }
  function stop(){ if (timer) { clearInterval(timer); timer = null; } }
  rail.addEventListener('mouseenter', function(){ paused = true; stop(); });
  rail.addEventListener('mouseleave', function(){ paused = false; start(); });
  rail.addEventListener('focusin', function(){ paused = true; stop(); });
  rail.addEventListener('focusout', function(){ paused = false; start(); });
  document.addEventListener('visibilitychange', function(){
    if (document.hidden) stop(); else start();
  });
  var prev = document.getElementById('nprev');
  var next = document.getElementById('nnext');
  if (prev) prev.addEventListener('click', function(){ show(i - 1); });
  if (next) next.addEventListener('click', function(){ show(i + 1); });
  for (var d = 0; d < dots.length; d++) {
    (function(n){
      dots[n].addEventListener('click', function(){ show(n); });
    })(d);
  }
  show(0);
  start();
})();
</script>
</body></html>
"""

    # Pills are rendered once and the header count is taken from that same
    # render, so the label can never disagree with the row it describes.
    _mp_html, _mp_n = build_macro_pills()

    reps = {
        "@@NOW@@": datetime.datetime.now(WIB).strftime("%d-%m-%Y %H:%M"),
        "@@EQ@@": fmt_usd(equity),
        "@@RETCOL@@": ret_col,
        "@@RETSIGN@@": ret_sign,
        "@@RET@@": ("%.2f" % abs(ret)).replace(".", ","),
        "@@START@@": fmt_usd(START),
        "@@USDCL@@": ("+" if usd_closed >= 0 else "-") + fmt_usd(abs(usd_closed)),
        "@@USDOP@@": ("+" if usd_open >= 0 else "-") + fmt_usd(abs(usd_open)),
        "@@CLS@@": "up" if usd_closed >= 0 else "down",
        "@@OPN@@": "up" if usd_open >= 0 else "down",
        "@@EXPO@@": "%d" % round(expo_pct),
        "@@EXPOC@@": "down" if expo_pct >= 20 else ("up" if expo_pct < 10 else "warnc"),
        # Built once: the header count must describe the pills actually rendered,
        # not the raw cache row count. Otherwise the card said "9 rilis" over an
        # 8-pill row because one row was dropped for having no forecast.
        "@@MACROPILLS@@": _mp_html,
        # News rail replaces the old iframe chart in .col1. An empty string is a
        # valid render when the RSS cache is missing -- the card then shows the
        # fallback line below instead of a dead iframe.
        "@@NEWSRAIL@@": build_news_carousel() or
                        '<div class="dim2">Belum ada berita tersimpan. '
                        'Fetcher jalan tiap jam bersama laporan makro.</div>',
        "@@NRES@@": str(_mp_n),
        # Quiet hours must be VISIBLE, not just enforced. A visitor who opens the
        # page at 02:00 and sees 0 signals would otherwise read it as a broken
        # scanner; this says the silence is intentional and until when.
        "@@QUIETBAR@@": ("""<div class="quietbar">🌙 <b>Jeda malam 23:00-07:00 WIB</b>
      — scanner berhenti, tidak ada sinyal atau posisi baru. Posisi terbuka tetap
      dipantau dan tetap bisa kena stop loss atau target.</div>""" if feed.get("quiet") else ""),
        "@@TICKER@@": build_ticker(),
        "@@FAVICON_SVG@@": favicon_b64("svg"),
        "@@FAVICON_32@@": favicon_b64("32"),
        "@@FAVICON_180@@": favicon_b64("180"),
        "@@WINPCT@@": str(max(0, min(100, win_pct))),
        "@@WIN@@": ("%.1f" % win_pct_dec).replace(".", ","),
        # Denominator of the winrate ring. Kept as its own placeholder (not
        # @@N@@) so the label cannot silently follow a future change to the
        # KPI tile -- it must always describe the rows the ring was built from.
        "@@NTRADE@@": str(S["n"]),
        "@@PF@@": ("%.2f" % S["pf"]).replace(".", ","),
        "@@AW@@": fmt_r(S["avgw"]),
        "@@AL@@": fmt_r(S["avgl"]),
        "@@N@@": str(S["n"]),
        "@@TOTR@@": fmt_r(S["r"]),
        "@@RCLS@@": rcls,
        "@@NO@@": str(len(opens)),
        # Distinct positions, not legs: `opens` is one record per entry, and the
        # explainer text said "21 posisi" while the card header said "12 posisi"
        # because 21 came from summing marks. Two different counts, one screen.
        "@@NSYM@@": str(len({p.get("symbol") for p in opens})),
        # Colour of the running-PnL pill: unknown at build time, so neutral
        # until prices.json arrives and paint() sets up/down.
        "@@DLTC@@": "dim2",
        "@@NLEG@@": str(sum(len(p.get("marks", [])) for p in opens)),
        "@@NPAIR@@": str(feed.get("n_pairs", 0)),
        "@@NPAIR2@@": str(feed.get("n_pairs", 0)),
        "@@NLEGACY@@": str(So["n"]),
        "@@FIBHEAD@@": fib_head,
        "@@FIBROWS@@": "".join(fib_rows),
        # Own analysis prose, so its numbers get the same emphasis as the
        # post-mortems. News titles are NOT passed through hi(): those are the
        # outlet's words and bolding digits inside a headline would edit them.
        "@@FIBNOTE@@": hi(fib_note),
        "@@NCLOSED@@": str(len(closed)),
        "@@N3@@": str(S3["n"]),
        "@@V3NOTE@@": (
            "<b>Jangan bandingkan angkanya dulu.</b> v3 belum punya satu pun trade tertutup; "
            "selisih sekarang cuma mencerminkan berapa lama masing-masing berjalan."
            if S3["n"] == 0 else
            "<b>Jangan bandingkan angkanya dulu.</b> v3 baru punya %d trade tertutup "
            "(%s) melawan %d milik v2 — sampelnya masih terlalu kecil untuk menyimpulkan "
            "siapa yang lebih baik." % (S3["n"], fmt_r(S3["r"]), S["n"])
        ),
        "@@TOTR3@@": fmt_r(S3["r"]),
        "@@R3CLS@@": "up" if S3["r"] > 0 else ("dim2" if S3["n"] == 0 else "down"),
        "@@NOV2@@": str(len(v2o)),
        "@@NOV3@@": str(len(v3o)),
        "@@OPENROWS@@": "".join(open_rows) or '<tr><td colspan="10" class="dim2">tidak ada</td></tr>',
        "@@CLOSEDROWS@@": "".join(closed_rows) or '<tr><td colspan="7" class="dim2">tidak ada</td></tr>',
        "@@HROWS@@": "".join(h_rows) or '<tr><td colspan="8" class="dim2">belum ada catatan</td></tr>',
        "@@NHOUR@@": str(len(hlog)),
        "@@SIGROWS@@": "".join(sig_rows) or '<tr><td colspan="6" class="dim2">tidak ada yang lolos</td></tr>',
        "@@FGEN@@": esc(fgen),
        "@@NSIG@@": str(len(fsig)),
        "@@REJ@@": esc(rej_txt),
        "@@PMBARS@@": "".join(pm_bars) or '<div class="dim2">belum ada SL</div>',
        "@@PMROWS@@": "".join(pm_rows) or '<tr><td colspan="6" class="dim2">belum ada SL</td></tr>',
        "@@PMSUM@@": esc(pm_summary) or "-",
        "@@FINDCARDS@@": "".join(find_cards) or '<div class="dim2">belum ada temuan</div>',
    }
    for k, v in reps.items():
        html = html.replace(k, v)

    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, "w") as f:
        f.write(html)
    left = [t for t in reps if "@@" in html and t in html]
    print("saved: %s (%d bytes)%s" % (
        OUT, len(html), "  LEFTOVER: " + ",".join(left) if left else ""))


if __name__ == "__main__":
    main()
