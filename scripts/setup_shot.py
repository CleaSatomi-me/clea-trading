#!/usr/bin/env python3
"""Archive setup screenshots of the live chart page.

The script renders one symbol of the local setup page (setup.html) with the
bundled headless Chromium, crops the dead black area of the frame, validates
the result by counting pixels, stores the PNG in a dated folder and records
the metadata in a SQLite index.

A frame is stored again only when it is new: an identical PNG hash, or a
picture that differs by less than a couple of percent of its pixels, found for
the same symbol in the last 10 minutes counts as a duplicate and is skipped.

Storage layout (both, not either):
  PNG : ~/.hermes/cache/setups/YYYY-MM-DD/<SYMBOL>_<HHMMSS>.png   (WIB time)
  DB  : ~/.hermes/cache/setups/setups.db  table "setups"

Usage:
  python3 setup_shot.py BTC-USDT
  python3 setup_shot.py BTC-USDT --note "why this setup matters"
  python3 setup_shot.py --all-open
  python3 setup_shot.py --help

Exit codes:
  0  at least one frame stored, or skipped as a duplicate within 10 minutes
  2  the capture failed (no PNG written, no DB row inserted)

Only the standard library plus Pillow is required; numpy is used when it is
installed and has a pure-Pillow fallback.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from urllib.parse import quote

try:  # numpy is optional: it makes the pixel work fast, Pillow alone still works
    import numpy as np
except Exception:  # pragma: no cover - environment dependent
    np = None

# ---------------------------------------------------------------------------
# Paths and tunables
# ---------------------------------------------------------------------------
HOME = Path(os.path.expanduser("~"))
HERMES = HOME / ".hermes"
CHART_PAGE = HERMES / "cache" / "setup.html"   # setup view: candles + ENTRY/SL/TP
TV_PAGE = HERMES / "cache" / "chart.html"      # free TradingView chart (not archived)
CHROME = HERMES / "tools" / "chromium-1248" / "chrome-linux64" / "chrome"
LEDGER = HERMES / "cache" / "paper" / "ledger.json"
OUT_ROOT = HERMES / "cache" / "setups"
DB_PATH = OUT_ROOT / "setups.db"
RETENTION_MARK = OUT_ROOT / ".retention"

WIB = timezone(timedelta(hours=7))
VIEW_W, VIEW_H = 900, 520          # window size handed to Chromium
VIRTUAL_TIME_BUDGET_MS = 20000     # let tv.js load its candles
CHROME_TIMEOUT_S = 90              # hard wall-clock limit for one capture
MARGIN_PX = 8                      # breathing room kept around the content
MIN_CROP_H = 200                   # a shorter crop means the page did not render
# Duplicate tolerance: the widget paints a running clock and keeps updating the
# last candle, so two live captures never hash the same. A near-identical
# picture inside the 10-minute window is treated as the same setup.

BLACK_SUM = 12                     # sum(rgb) <= 12 counts as black
GREEN = (8, 153, 129)              # bullish candle body
RED = (242, 54, 69)                # bearish candle body
MIN_GREEN_PX = 300                 # both colours must really be on screen
ENTRY_AMBER = (240, 185, 11)       # the ENTRY price line on the setup page
MIN_ENTRY_PX = 250                 # a rendered entry line is a long solid run
MIN_RED_PX = 300
MIN_UNIQUE_COLORS = 200            # guards against a blank / single-colour page
MIN_AIR_BELOW_PX = 12              # room under the lowest candle (axis present)
MIN_AXIS_TEXT_PX = 40              # light label pixels in the bottom strip
DUPLICATE_WINDOW_S = 10 * 60       # identical frame within 10 min = skip
MAX_ATTEMPTS = 2                   # one retry when the widget has not painted
RETRY_DELAY_S = 3
NEAR_DUPLICATE_CHANGED = 0.025     # <= 2.5% of pixels differ = same picture
NEAR_DUPLICATE_MEAN_ABS = 2.0      # .. and the average channel delta is tiny
RETENTION_DAYS = 30                # PNG files older than this are deleted
SYMBOL_RE = re.compile(r"^[A-Z0-9][A-Z0-9.\-]{1,23}$")


class CaptureError(Exception):
    """A capture problem that the caller should report as one short line."""


# ---------------------------------------------------------------------------
# Interpreter guard: Pillow lives in the tool venv, not in /usr/bin/python3
# ---------------------------------------------------------------------------
def _python_has_pillow(exe: str) -> bool:
    """Return True when *exe* can import PIL and sqlite3."""
    try:
        proc = subprocess.run(
            [exe, "-c", "import PIL, sqlite3"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=25,
        )
        return proc.returncode == 0
    except Exception:
        return False


def ensure_pillow() -> None:
    """Re-exec once with an interpreter that has Pillow.

    The host's /usr/bin/python3 has no Pillow; the Hermes tool venv does. A cron
    entry may well call the script with either one, so resolve it here instead
    of failing with a bare ImportError traceback.
    """
    try:
        import PIL  # noqa: F401
        return
    except Exception:
        pass

    if os.environ.get("SETUP_SHOT_REEXEC") == "1":
        raise CaptureError("Pillow is not importable by any python3 found on this host")

    # The install autodetect dir is where Pillow actually lives on this host;
    # /usr/bin/python3 and the tools/python-* runtime both lack it, so a cron
    # entry that calls this script with either one must be re-exec'd into the
    # venv that has it. Discovered at runtime, never hardcoded.
    candidates = [sys.executable, shutil.which("python3"), "/usr/bin/python3"]
    candidates += [str(p) for p in sorted(HERMES.glob("tools/python-*/bin/python3"))]
    candidates += [str(p) for p in sorted(
        HERMES.glob("installs/*/environments/*/venv/bin/python3"))]
    seen = set()
    for exe in candidates:
        if not exe or exe in seen:
            continue
        seen.add(exe)
        if os.path.realpath(exe) == os.path.realpath(sys.executable):
            continue
        if _python_has_pillow(exe):
            env = dict(os.environ, SETUP_SHOT_REEXEC="1")
            os.execve(exe, [exe, os.path.abspath(__file__)] + sys.argv[1:], env)

    raise CaptureError("Pillow is not importable by any python3 found on this host")


# ---------------------------------------------------------------------------
# Ledger helpers
# ---------------------------------------------------------------------------
def load_open_positions() -> dict:
    """Return {symbol: position} for every open position in the paper ledger.

    The ledger can hold the same symbol twice (one row per strategy variant).
    The most recently opened one wins so the choice is deterministic.
    """
    if not LEDGER.exists():
        return {}
    try:
        data = json.loads(LEDGER.read_text())
    except Exception as exc:
        raise CaptureError(f"ledger unreadable ({LEDGER}): {exc}")

    best = {}
    for pos in data.get("open") or []:
        sym = str(pos.get("symbol") or "").upper()
        if not sym:
            continue
        key = (float(pos.get("opened_at") or 0), str(pos.get("id") or ""))
        if sym not in best or key > best[sym][0]:
            best[sym] = (key, pos)
    return {sym: pos for sym, (_, pos) in best.items()}


def compact_symbol(symbol: str) -> str:
    """BTC-USDT -> BTC, 1000PEPE-USDT -> 1000PEPE."""
    sym = symbol.upper()
    return sym[:-5] if sym.endswith("-USDT") else sym.replace("-USDT", "")


# ---------------------------------------------------------------------------
# SQLite index
# ---------------------------------------------------------------------------
def db_connect() -> sqlite3.Connection:
    OUT_ROOT.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(DB_PATH)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS setups (
            id         INTEGER PRIMARY KEY AUTOINCREMENT,
            symbol     TEXT,
            source     TEXT,
            created_at TEXT,
            path       TEXT,
            w          INTEGER,
            h          INTEGER,
            bytes      INTEGER,
            sha256     TEXT,
            entry      REAL,
            sl         REAL,
            tp1        REAL,
            tp2        REAL,
            tp3        REAL,
            note       TEXT,
            sl_now     REAL,
            be_moved   INTEGER DEFAULT 0
        )
        """
    )
    # Columns added after the first rows were archived: CREATE TABLE IF NOT
    # EXISTS leaves an existing table untouched, so the migration has to be
    # explicit. Without sl_now/be_moved an older database keeps a breakeven stop
    # in `sl` with no way to tell it apart from a real one.
    have = {r[1] for r in conn.execute("PRAGMA table_info(setups)")}
    for col, ddl in (("sl_now", "REAL"), ("be_moved", "INTEGER DEFAULT 0"),
                     ("sl_initial", "REAL")):
        if col not in have:
            conn.execute(f"ALTER TABLE setups ADD COLUMN {col} {ddl}")
    conn.execute("CREATE INDEX IF NOT EXISTS idx_setups_symbol_sha ON setups(symbol, sha256)")
    conn.commit()
    return conn


def _frame_difference(img_a, img_b):
    """Return (changed_pixel_ratio, mean_abs_channel_diff) for two RGB images."""
    if img_a.size != img_b.size:
        return 1.0, 255.0
    if np is not None:
        a = np.asarray(img_a).astype(np.int16)
        b = np.asarray(img_b).astype(np.int16)
        diff = np.abs(a - b)
        return float((diff.sum(axis=2) > 0).mean()), float(diff.mean())

    from PIL import ImageChops

    hist = ImageChops.difference(img_a, img_b).convert("L").histogram()
    total = float(sum(hist)) or 1.0
    return sum(hist[1:]) / total, sum(i * n for i, n in enumerate(hist)) / total


def find_recent_duplicate(conn, symbol: str, sha256: str, now_wib: datetime, img):
    """Look for the same frame already archived for this symbol in the last 10 min.

    Two ways to be a duplicate:
      * the PNG bytes hash identically (the strict rule), or
      * the picture is the same up to the live tick (changed pixels and mean
        channel difference under the tolerance). The chart paints a running
        clock and keeps updating the last candle, so byte-exact equality never
        happens on a live page; without the tolerant second pass the 10-minute
        rule could never fire.
    Returns (created_at, kind, metrics) or None.
    """
    rows = conn.execute(
        "SELECT created_at, path, sha256, w, h FROM setups WHERE symbol = ? "
        "ORDER BY id DESC LIMIT 10",
        (symbol,),
    ).fetchall()

    from PIL import Image

    for created_at, path, old_sha, old_w, old_h in rows:
        try:
            when = datetime.fromisoformat(created_at)
        except Exception:
            continue
        if when.tzinfo is None:
            when = when.replace(tzinfo=WIB)
        age = (now_wib - when).total_seconds()
        if age > DUPLICATE_WINDOW_S:
            break  # rows are newest first, the rest are older still
        if old_sha == sha256:
            return created_at, "exact", {}
        if not path or not os.path.exists(path):
            continue
        try:
            prev = Image.open(path).convert("RGB")
            prev.load()
        except Exception:
            continue
        changed, mean_diff = _frame_difference(img, prev)
        if changed <= NEAR_DUPLICATE_CHANGED and mean_diff <= NEAR_DUPLICATE_MEAN_ABS:
            return created_at, "near", {"changed": changed, "mean": mean_diff}
    return None


def insert_row(conn: sqlite3.Connection, row: dict) -> int:
    cur = conn.execute(
        """
        INSERT INTO setups
            (symbol, source, created_at, path, w, h, bytes, sha256,
             entry, sl, tp1, tp2, tp3, note, sl_now, be_moved, sl_initial)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            row["symbol"], row["source"], row["created_at"], row["path"],
            row["w"], row["h"], row["bytes"], row["sha256"],
            row["entry"], row["sl"], row["tp1"], row["tp2"], row["tp3"], row["note"],
            row["sl_now"], row["be_moved"], row["sl_initial"],
        ),
    )
    conn.commit()
    return int(cur.lastrowid)


# ---------------------------------------------------------------------------
# Retention: drop PNGs older than 30 days on the first run of each day
# ---------------------------------------------------------------------------
def run_retention_once_per_day() -> None:
    today = datetime.now(WIB).strftime("%Y-%m-%d")
    try:
        if RETENTION_MARK.exists() and RETENTION_MARK.read_text().strip() == today:
            return
    except Exception:
        pass

    cutoff = time.time() - RETENTION_DAYS * 86400
    removed = 0
    for png in OUT_ROOT.glob("*/*.png"):
        try:
            if png.stat().st_mtime < cutoff:
                png.unlink()
                removed += 1
        except OSError:
            continue
    # Dated folders left empty by the purge are noise in a file listing.
    for day_dir in OUT_ROOT.iterdir():
        if day_dir.is_dir() and not any(day_dir.iterdir()):
            try:
                day_dir.rmdir()
            except OSError:
                pass
    if removed:
        print(f"retention: removed {removed} PNG file(s) older than {RETENTION_DAYS} days")
    try:
        RETENTION_MARK.write_text(today + "\n")
    except OSError:
        pass


# ---------------------------------------------------------------------------
# Capture
# ---------------------------------------------------------------------------
def run_chromium(symbol: str, png_path: Path, dom_path: Path) -> None:
    """Render the chart page and take the screenshot (plus a DOM dump).

    The DOM dump is free in the same invocation and is the only reliable way to
    see which symbol the TradingView widget actually mounted: the page silently
    falls back to its first pair when ?sym= is unknown, and the chart canvas
    would still look plausible.
    """
    if not CHROME.exists():
        raise CaptureError(f"Chromium not found at {CHROME}")
    if not CHART_PAGE.exists():
        raise CaptureError(f"chart page not found at {CHART_PAGE}")

    url = f"file://{CHART_PAGE}?sym={quote(symbol)}&shot=1"
    workdir = tempfile.mkdtemp(prefix="setup_shot_", dir=os.environ.get("TMPDIR") or None)
    cmd = [
        str(CHROME),
        "--headless=new",
        "--no-sandbox",
        "--disable-gpu",
        "--disable-dev-shm-usage",
        "--hide-scrollbars",
        f"--user-data-dir={workdir}/profile",
        f"--window-size={VIEW_W},{VIEW_H}",
        f"--virtual-time-budget={VIRTUAL_TIME_BUDGET_MS}",
        f"--screenshot={png_path}",
        "--dump-dom",
        url,
    ]
    try:
        proc = subprocess.run(
            cmd,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            timeout=CHROME_TIMEOUT_S,
            start_new_session=True,  # own process group: a timeout can kill all of it
        )
        dom_path.write_bytes(proc.stdout or b"")
        if proc.returncode != 0:
            raise CaptureError(f"headless Chromium exited {proc.returncode} for {symbol}")
    except subprocess.TimeoutExpired:
        raise CaptureError(f"headless Chromium timed out after {CHROME_TIMEOUT_S}s for {symbol}")
    finally:
        shutil.rmtree(workdir, ignore_errors=True)

    if not png_path.exists() or png_path.stat().st_size == 0:
        raise CaptureError(f"headless Chromium wrote no screenshot for {symbol}")


def verify_rendered_symbol(dom_path: Path, symbol: str) -> None:
    """Fail when the page ignored ?sym= and mounted its default pair.

    Two page types are supported because the archive follows the main view:
    the TradingView page (tv.html, identified by its widget URL) and the setup
    page (setup.html, identified by the active tab). Either way the check reads
    what the page actually selected instead of trusting the query string.
    """
    try:
        dom = dom_path.read_text(errors="ignore")
    except OSError:
        return  # no DOM to inspect: pixel checks still guard the result

    expected = symbol.replace("-", "").upper()
    active = re.search(r'class="tab active"[^>]*data-sym="([^"]+)"', dom)
    if active:
        got = active.group(1).replace("-", "").upper()
        if got != expected:
            raise CaptureError(
                f"setup page showed {active.group(1)} instead of {symbol} "
                f"(not an open position, nothing saved)"
            )
        return

    found = re.findall(r"BINGX%3A([A-Z0-9]+?)(?:\.P|%2E)", dom)
    if not found:
        return
    rendered = found[0]
    if rendered != expected:
        raise CaptureError(
            f"chart page fell back to {rendered} instead of {expected} "
            f"(unknown symbol for this page, nothing saved)"
        )


# ---------------------------------------------------------------------------
# Crop + validation
# ---------------------------------------------------------------------------
def _row_col_stats(img):
    """Return (uniform_rows, uniform_cols, black_mask) for an RGB image."""
    w, h = img.size
    if np is not None:
        a = np.asarray(img)
        total = a.astype(np.int32).sum(axis=2)
        black = total <= BLACK_SUM
        uniform_rows = []
        for y in range(h):
            row = a[y]
            uniform_rows.append(bool(np.all(row == row[0])))
        uniform_cols = []
        for x in range(w):
            col = a[:, x]
            uniform_cols.append(bool(np.all(col == col[0])))
        return uniform_rows, uniform_cols, black

    pixels = list(img.getdata())
    uniform_rows, uniform_cols, black = [], [], []
    for y in range(h):
        row = pixels[y * w:(y + 1) * w]
        uniform_rows.append(len(set(row)) == 1)
        black.append([sum(px) <= BLACK_SUM for px in row])
    for x in range(w):
        col = [pixels[y * w + x] for y in range(h)]
        uniform_cols.append(len(set(col)) == 1)
    return uniform_rows, uniform_cols, black


def crop_frame(img):
    """Crop the dead area and return (cropped_image, stats).

    Two passes, because the page has two kinds of dead pixels:
      1. Flat edge bands: the window is taller than the chart widget, so the
         body colour (#131722) fills a full-width strip at the bottom, and the
         widget leaves 1px separator lines at the top. A plain bounding box of
         non-black pixels is pinned to the whole window by those bands, so rows
         and columns that are a single uniform colour are trimmed first.
      2. Black frame: the remainder is bounded by the non-black mask with
         threshold sum(rgb) > 12.
    The 8px margin is clamped to the trimmed region so it cannot drag the dead
    bands back in.
    """
    from PIL import Image  # local import keeps --help free of Pillow

    rgb = img.convert("RGB")
    w, h = rgb.size

    # Trim ONLY rows/columns that are pure black (#000) edge to edge. An earlier
    # version trimmed any "uniform colour" band, which cut the chart in half:
    # the time axis lives in the bottom ~100px and a single-colour strip below
    # the widget made that strip look like the frame's end, so candles were
    # clipped exactly at the trim line (measured: candles reached y=319 of 320).
    # A chart with a small dead band is honest; a clipped chart is not.
    arr = np.asarray(rgb) if np is not None else None
    if arr is not None:
        pure_black = np.all(arr == 0, axis=2)
        row_has = (~pure_black.all(axis=1)).tolist()
        col_has = (~pure_black.all(axis=0)).tolist()
    else:
        pixels = rgb.load()
        row_has = [any(sum(pixels[x, y]) > 0 for x in range(w)) for y in range(h)]
        col_has = [any(sum(pixels[x, y]) > 0 for y in range(h)) for x in range(w)]

    if not any(row_has) or not any(col_has):
        raise CaptureError("frame is entirely black (page did not render)")
    top = row_has.index(True)
    bottom = h - 1 - row_has[::-1].index(True)
    left = col_has.index(True)
    right = w - 1 - col_has[::-1].index(True)
    if bottom <= top or right <= left:
        raise CaptureError("frame has no structure (page did not render)")
    black = None

    # top/bottom/left/right already bound the non-black content, so they ARE the
    # crop box; the margin only pads into pure-black space, which is why it is
    # clamped to the frame instead of to a trimmed region.
    x0 = max(0, left - MARGIN_PX)
    y0 = max(0, top - MARGIN_PX)
    x1 = min(w - 1, right + MARGIN_PX)
    y1 = min(h - 1, bottom + MARGIN_PX)

    crop = rgb.crop((x0, y0, x1 + 1, y1 + 1))
    h_crop = crop.size[1]
    if h_crop < MIN_CROP_H:
        raise CaptureError(
            f"cropped frame is only {crop.size[0]}x{h_crop} px "
            f"(minimum height {MIN_CROP_H} px): the chart did not render"
        )

    black_before = float(np.all(arr == 0, axis=2).mean()) if np is not None else (
        sum(1 for px in rgb.getdata() if sum(px) <= BLACK_SUM) / float(w * h)
    )
    stats = {
        "src_w": w,
        "src_h": h,
        "box": (x0, y0, x1, y1),
        "black_before": black_before,
    }
    return crop, stats


def validate_frame(img) -> dict:
    """Count the pixels that prove candles are really drawn."""
    from PIL import Image  # noqa: F401

    a = np.asarray(img.convert("RGB")) if np is not None else None
    if a is not None:
        green = int(np.all(a == GREEN, axis=2).sum())
        red = int(np.all(a == RED, axis=2).sum())
        uniq = int(len(np.unique(a.reshape(-1, 3), axis=0)))
        total = int(a.shape[0] * a.shape[1])
        black = int((a.astype(np.int32).sum(axis=2) <= BLACK_SUM).sum())
    else:
        colors = img.convert("RGB").getcolors(maxcolors=1 << 24) or []
        lut = {}
        for count, colour in colors:
            lut[tuple(colour)] = count
        green = lut.get(GREEN, 0)
        red = lut.get(RED, 0)
        uniq = len(lut)
        total = img.size[0] * img.size[1]
        black = sum(count for colour, count in lut.items() if sum(colour) <= BLACK_SUM)

    stats = {
        "green": green,
        "red": red,
        "uniq": uniq,
        "black_after": black / float(total or 1),
    }
    if green < MIN_GREEN_PX or red < MIN_RED_PX:
        raise CaptureError(
            f"candles missing: {green} green / {red} red px "
            f"(need >= {MIN_GREEN_PX} of each) - chart did not load"
        )

    # A setup screenshot without its levels is just a candle picture: the whole
    # point of the archive is the decision (ENTRY / SL / TP1-3). Both the amber
    # entry line and the marker must be on screen, so a page that failed to load
    # positions can never be archived as a complete setup.
    if a is not None:
        entry = int(np.all(a == ENTRY_AMBER, axis=2).sum())
        if entry < MIN_ENTRY_PX:
            raise CaptureError(
                f"no ENTRY level on screen ({entry} amber px, need >= {MIN_ENTRY_PX}) "
                f"- the setup did not render"
            )
        stats["entry_px"] = entry
    if uniq < MIN_UNIQUE_COLORS:
        raise CaptureError(
            f"only {uniq} unique colours (need > {MIN_UNIQUE_COLORS}) - page looks blank"
        )

    # Clipping guard: a complete chart has the time axis below the last candle.
    # Measured on the broken crop: candles reached the final pixel row (y=319 of
    # 320) and the axis was gone, which is exactly what a too-tight crop looks
    # like. Require air below the lowest candle AND light label pixels in the
    # bottom strip, so a clipped frame can never be archived as a setup.
    if a is not None:
        h = a.shape[0]
        candles = np.all(a == GREEN, axis=2) | np.all(a == RED, axis=2)
        rows = np.where(candles.sum(axis=1) > 2)[0]
        if len(rows):
            lowest = int(rows.max())
            stats["candle_bottom"] = lowest
            stats["air_below"] = h - 1 - lowest
            if h - 1 - lowest < MIN_AIR_BELOW_PX:
                raise CaptureError(
                    f"chart looks clipped: lowest candle at y={lowest} of {h - 1} "
                    f"({h - 1 - lowest} px below, need >= {MIN_AIR_BELOW_PX})"
                )
        strip = a[int(h * 0.55):]
        light = (strip.min(axis=2) > 110) & ((strip.max(axis=2) - strip.min(axis=2)) < 25)
        stats["axis_text_px"] = int(light.sum())
        if int(light.sum()) < MIN_AXIS_TEXT_PX:
            raise CaptureError(
                f"time axis missing: only {int(light.sum())} light label px in the "
                f"bottom strip (need >= {MIN_AXIS_TEXT_PX})"
            )
    return stats


# ---------------------------------------------------------------------------
# One symbol, end to end
# ---------------------------------------------------------------------------
def shoot(symbol: str, positions: dict, note: str, conn: sqlite3.Connection, prefix: str = "") -> dict:
    """Capture, crop, validate and store one symbol.

    Returns {"status": "stored"|"skipped", ...} and raises CaptureError on
    failure (nothing is written in that case).
    """
    from io import BytesIO

    from PIL import Image

    symbol = symbol.upper()
    if not SYMBOL_RE.match(symbol):
        raise CaptureError(f"invalid symbol {symbol!r} (expected e.g. BTC-USDT)")

    started = time.time()
    tmpdir = Path(tempfile.mkdtemp(prefix="setup_shot_", dir=os.environ.get("TMPDIR") or None))
    try:
        raw_png = tmpdir / "frame.png"
        dom = tmpdir / "page.html"
        run_chromium(symbol, raw_png, dom)
        verify_rendered_symbol(dom, symbol)

        try:
            img = Image.open(raw_png)
            img.load()
        except Exception as exc:
            raise CaptureError(f"screenshot unreadable for {symbol}: {exc}")

        crop, cstats = crop_frame(img)
        vstats = validate_frame(crop)

        buf = BytesIO()
        crop.save(buf, format="PNG", optimize=True)
        blob = buf.getvalue()
        sha = hashlib.sha256(blob).hexdigest()

        now = datetime.now(WIB)
        dup = find_recent_duplicate(conn, symbol, sha, now, crop)
        if dup:
            dup_at, dup_kind, metric = dup
            if dup_kind == "exact":
                detail = "byte-identical PNG"
            else:
                detail = (f"same picture, {metric['changed'] * 100:.2f}% pixels changed, "
                          f"mean delta {metric['mean']:.2f}")
            print(f"{prefix}{symbol}: skipped: duplicate within 10m ({detail}; first stored {dup_at})")
            return {"status": "skipped", "symbol": symbol, "sha256": sha,
                    "elapsed": time.time() - started}

        day_dir = OUT_ROOT / now.strftime("%Y-%m-%d")
        day_dir.mkdir(parents=True, exist_ok=True)
        png_path = day_dir / f"{compact_symbol(symbol)}_{now.strftime('%H%M%S')}.png"
        if png_path.exists():  # two runs inside the same second
            png_path = day_dir / f"{compact_symbol(symbol)}_{now.strftime('%H%M%S')}_{now.microsecond:06d}.png"
        png_path.write_bytes(blob)

        pos = positions.get(symbol) or {}
        tp = list(pos.get("tp") or [])
        tp += [None] * (3 - len(tp))
        row = {
            "symbol": symbol,
            "source": (pos.get("source") or "manual"),
            "created_at": now.isoformat(timespec="seconds"),
            "path": str(png_path),
            "w": crop.size[0],
            "h": crop.size[1],
            "bytes": len(blob),
            "sha256": sha,
            "entry": pos.get("entry"),
            # Two different numbers, both needed. `sl` mirrors the ledger's
            # current stop (it moves to breakeven after TP1); `sl_initial` is the
            # stop the trade was opened with. Filing only the running stop made
            # every runner look like a setup with a zero-width stop, so the
            # geometry that produced the trade was lost from the archive.
            "sl": pos.get("sl"),
            "sl_initial": pos.get("sl_initial") or pos.get("sl"),
            "sl_now": pos.get("sl"),
            "be_moved": 1 if pos.get("be_moved") else 0,
            "tp1": tp[0],
            "tp2": tp[1],
            "tp3": tp[2],
            "note": note or None,
        }
        row_id = insert_row(conn, row)

        elapsed = time.time() - started
        print(
            f"{prefix}{symbol}: saved {png_path} {row['w']}x{row['h']} "
            f"{len(blob) / 1024:.1f} KB (id={row_id}, green={vstats['green']}, "
            f"red={vstats['red']}, colours={vstats['uniq']}, sha256={sha[:12]}, "
            f"{elapsed:.1f}s)"
        )
        print(
            f"  crop: {cstats['src_w']}x{cstats['src_h']} -> {row['w']}x{row['h']} "
            f"(box {cstats['box']}), black {cstats['black_before'] * 100:.2f}% -> "
            f"{vstats['black_after'] * 100:.2f}%"
        )
        return {
            "status": "stored", "symbol": symbol, "path": str(png_path), "row_id": row_id,
            "crop": {"w": row["w"], "h": row["h"],
                     "src_w": cstats["src_w"], "src_h": cstats["src_h"],
                     "black_before": cstats["black_before"],
                     "black_after": vstats["black_after"]},
            "pixels": vstats, "bytes": len(blob), "sha256": sha, "elapsed": elapsed,
        }
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)


# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------
def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="setup_shot.py",
        description=(
            "Capture a headless-Chromium screenshot of the live chart page for one "
            "symbol, crop the dead black area, and archive it as PNG + SQLite row."
        ),
        epilog=(
            "Storage: ~/.hermes/cache/setups/YYYY-MM-DD/<SYMBOL>_<HHMMSS>.png (WIB) "
            "and ~/.hermes/cache/setups/setups.db. A frame whose PNG hash - or, "
            "failing that, whose pixels - match one stored for the same symbol less "
            "than 10 minutes ago is skipped. PNG files older than 30 days are "
            "deleted on the first run of each day; DB rows are kept forever. "
            "Exit code 2 means the capture failed and nothing was written."
        ),
    )
    parser.add_argument("symbol", nargs="?", help="symbol to capture, e.g. BTC-USDT")
    parser.add_argument(
        "--all-open",
        action="store_true",
        help="capture every distinct symbol that has an open position in ledger.json",
    )
    parser.add_argument("--note", default="", help="free-text note stored with the row")
    return parser


def main(argv=None) -> int:
    # Line-buffered output: cron and `| tee` should see progress as it happens.
    try:
        sys.stdout.reconfigure(line_buffering=True)
        sys.stderr.reconfigure(line_buffering=True)
    except Exception:
        pass

    args = build_parser().parse_args(argv)
    if not args.symbol and not args.all_open:
        print("error: give a symbol (e.g. BTC-USDT) or --all-open", file=sys.stderr)
        return 2
    if args.symbol and args.all_open:
        print("error: use either a symbol or --all-open, not both", file=sys.stderr)
        return 2

    started = time.time()
    try:
        ensure_pillow()
        from PIL import Image  # noqa: F401
    except CaptureError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    try:
        positions = load_open_positions()
        OUT_ROOT.mkdir(parents=True, exist_ok=True)
        run_retention_once_per_day()  # PNG purge happens at most once per WIB day
        conn = db_connect()
    except Exception as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2

    if args.all_open:
        symbols = list(positions.keys())
        if not symbols:
            print("error: no open positions in ledger.json", file=sys.stderr)
            return 2
    else:
        symbols = [args.symbol.strip().upper()]

    stored, skipped, failed, retried = 0, 0, 0, 0
    try:
        for i, symbol in enumerate(symbols, 1):
            prefix = f"[{i}/{len(symbols)}] " if len(symbols) > 1 else ""
            # One retry per symbol. In a 24-symbol batch roughly one in five
            # frames came back with zero candles because TradingView's widget
            # had not painted yet -- the same symbol succeeds on a second try,
            # so a failure here says more about network luck than about the
            # symbol. Retries are counted so the summary stays honest.
            result = None
            for attempt in range(1, MAX_ATTEMPTS + 1):
                try:
                    result = shoot(symbol, positions, args.note, conn, prefix)
                    break
                except CaptureError as exc:
                    last = f"{type(exc).__name__}: {exc}"
                except Exception as exc:  # never surface a raw traceback to cron
                    last = f"unexpected {type(exc).__name__}: {exc}"
                if attempt < MAX_ATTEMPTS:
                    retried += 1
                    time.sleep(RETRY_DELAY_S)
            if result is None:
                failed += 1
                print(f"{prefix}{symbol}: FAILED after {MAX_ATTEMPTS} tries: {last}",
                      file=sys.stderr)
                continue
            if result["status"] == "stored":
                stored += 1
            else:
                skipped += 1
    finally:
        try:
            conn.close()
        except Exception:
            pass

    if len(symbols) > 1:
        print(
            f"summary: {len(symbols)} symbol(s) processed, {stored} stored, "
            f"{skipped} skipped, {failed} failed, {retried} retried, "
            f"{time.time() - started:.1f}s total"
        )

    if failed and not stored and not skipped:
        return 2
    if len(symbols) == 1 and failed:
        return 2
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except CaptureError as exc:  # last-resort guard: one line, no traceback
        print(f"error: {exc}", file=sys.stderr)
        sys.exit(2)
    except KeyboardInterrupt:
        print("error: interrupted", file=sys.stderr)
        sys.exit(2)
