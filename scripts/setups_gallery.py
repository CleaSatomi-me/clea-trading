#!/usr/bin/env python3
"""
Publish the setup-screenshot archive as a static page inside the public repo.

setup_shot.py writes the ground truth: one PNG per capture in
~/.hermes/cache/setups/<date>/ plus one row per capture in setups.db. This
script turns that into something browsable on GitHub Pages:

    docs/setups.html        gallery (self-contained, no CDN, dark theme)
    docs/setups.json        the same metadata for other pages
    docs/setups/<name>.png  published copies of recent frames

Rules that keep the repo honest and small:
  * images are deduplicated by sha256, so an identical frame is stored once;
  * only frames newer than --days are published, older ones are removed from
    the repo (dB rows stay: the ledger must not lose history);
  * output is deterministic (newest first), so sync_repo.sh can tell whether
    anything changed with cmp instead of committing noise.

Usage:
    setups_gallery.py                 # publish last 14 days
    setups_gallery.py --days 30
    setups_gallery.py --dry-run
"""

import argparse
import html
import json
import os
import shutil
import sqlite3
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

WIB = timezone(timedelta(hours=7))
CACHE = Path.home() / ".hermes" / "cache" / "setups"
DB = CACHE / "setups.db"
REPO = Path.home() / "repos" / "clea-trading"
DOCS = REPO / "docs"
IMG_DIR = DOCS / "setups"


def load_rows(days: int):
    cutoff = datetime.now(WIB) - timedelta(days=days)
    con = sqlite3.connect(DB)
    con.row_factory = sqlite3.Row
    rows = []
    for r in con.execute(
        "SELECT id,symbol,source,created_at,path,w,h,bytes,sha256,"
        "entry,sl,tp1,tp2,tp3,note,sl_now,be_moved,sl_initial FROM setups ORDER BY id DESC"
    ):
        try:
            ts = datetime.fromisoformat(r["created_at"])
        except Exception:
            continue
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=WIB)
        if ts < cutoff:
            continue
        if not r["path"] or not Path(r["path"]).is_file():
            continue
        d = dict(r)
        d["ts"] = ts
        rows.append(d)
    con.close()
    return rows


PUB_MAX_W = 720            # published copy is downscaled to this width
PUB_PALETTE = 128          # adaptive palette size for those published frames


def publish_images(rows, dry_run=False):
    """Copy each distinct frame into docs/setups/ once. Returns {id: relpath}.

    The copy that goes into git is downscaled to PUB_MAX_W: the full-resolution
    PNG stays in ~/.hermes/cache/setups (that is the archive of record), while
    the public page only needs enough pixels to read the candles on a phone.
    Committing 24 full-size frames a day added ~900 KB of history per day that
    can never be removed from git again.
    """
    IMG_DIR.mkdir(parents=True, exist_ok=True)
    downscale_errors = []
    # exact mapping comes from the files we wrote ourselves: sha8 is the suffix
    published = {}
    for name in os.listdir(IMG_DIR):
        if name.endswith(".png") and "_" in name:
            published[name.rsplit("_", 1)[-1][:-4]] = name
    out = {}
    made = 0
    for r in rows:
        sha = (r["sha256"] or "")[:8]
        if not sha:
            continue
        name = published.get(sha)
        if name is None:
            sym = "".join(c for c in r["symbol"] if c.isalnum() or c in "-_") or "chart"
            stamp = r["ts"].strftime("%Y%m%d-%H%M%S")
            name = f"{sym}_{stamp}_{sha}.png"
            if not dry_run:
                try:
                    from PIL import Image as _Img
                    with _Img.open(r["path"]) as im:
                        im = im.convert("RGB")
                        if im.width > PUB_MAX_W:
                            h = round(im.height * PUB_MAX_W / im.width)
                            im = im.resize((PUB_MAX_W, h), _Img.LANCZOS)
                        # Charts are flat UI colours, so an adaptive palette is
                        # visually near-lossless and about a third of the size
                        # (measured: 65 KB RGB -> 22 KB with 128 colours).
                        im.convert("P", palette=_Img.ADAPTIVE,
                                   colors=PUB_PALETTE).save(
                            IMG_DIR / name, optimize=True)
                except Exception as exc:  # loud, not silent: see ensure_pillow()
                    downscale_errors.append(f"{name}: {type(exc).__name__}: {exc}")
                    shutil.copy2(r["path"], IMG_DIR / name)
                published[sha] = name
            made += 1
        out[r["id"]] = "setups/" + name
    keep = {n for n in published.values()}
    removed = 0
    for p in IMG_DIR.glob("*.png"):
        if p.name not in keep:
            if not dry_run:
                p.unlink()
            removed += 1
    return out, made, removed, downscale_errors


PAGE = """<!doctype html>
<html lang="id"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width,initial-scale=1">
<title>Arsip setup - Clea</title>
<style>
:root{{--bg:#0b0e14;--card:#151a24;--line:#232a38;--tx:#e6ebf5;--dim:#8b97ab;--acc:#4da3ff;
--up:#089981;--down:#f23645}}
*{{box-sizing:border-box}}
body{{margin:0;background:var(--bg);color:var(--tx);
font:14px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif}}
header{{position:sticky;top:0;z-index:5;background:rgba(11,14,20,.94);
backdrop-filter:blur(8px);border-bottom:1px solid var(--line);padding:12px 16px}}
h1{{margin:0 0 2px;font-size:17px;font-weight:650;letter-spacing:.2px}}
.sub{{color:var(--dim);font-size:12px}}
.bar{{display:flex;gap:8px;flex-wrap:wrap;align-items:center;margin-top:10px}}
input[type=search]{{flex:1 1 180px;min-width:140px;background:#10151e;color:var(--tx);
border:1px solid var(--line);border-radius:8px;padding:7px 10px;font-size:13px}}
input[type=search]:focus{{outline:none;border-color:var(--acc)}}
.chip{{background:#10151e;border:1px solid var(--line);color:var(--dim);
border-radius:999px;padding:5px 11px;font-size:12px;cursor:pointer}}
.chip.on{{background:#1b2a45;border-color:var(--acc);color:#fff}}
main{{padding:14px 16px 40px}}
.grid{{display:grid;gap:12px;grid-template-columns:repeat(auto-fill,minmax(258px,1fr))}}
.card{{background:var(--card);border:1px solid var(--line);border-radius:12px;
overflow:hidden;cursor:pointer}}
.card img{{display:block;width:100%;height:auto;background:#000}}
.meta{{padding:9px 11px 11px}}
.sym{{font-weight:650;font-size:13px;display:flex;justify-content:space-between;gap:8px}}
.sym span{{color:var(--dim);font-weight:400;font-size:11px}}
.lv{{color:var(--dim);font-size:11.5px;margin-top:4px;display:flex;flex-wrap:wrap;gap:0 10px}}
.lv b{{color:var(--tx);font-weight:550}}
.note{{color:var(--dim);font-size:11px;margin-top:5px;font-style:italic}}
.empty{{color:var(--dim);padding:40px 0;text-align:center}}
footer{{color:var(--dim);font-size:11.5px;border-top:1px solid var(--line);
padding:14px 16px;margin-top:8px}}
#lb{{position:fixed;inset:0;background:rgba(0,0,0,.92);display:none;z-index:50;
align-items:center;justify-content:center;flex-direction:column;gap:10px;padding:16px}}
#lb.on{{display:flex}}
#lb img{{max-width:100%;max-height:84vh;border-radius:8px}}
#lb .cap{{color:#cfd8e8;font-size:12.5px;text-align:center}}
#lb .nav{{position:absolute;top:0;bottom:0;width:26%;cursor:pointer}}
#lb .nav.l{{left:0}}#lb .nav.r{{right:0}}
</style></head><body>
<header>
<h1>Arsip setup</h1>
<div class="sub">__COUNT__ frame · __SPAN__ · terbaru dulu</div>
<div class="bar">
<input id="q" type="search" placeholder="cari simbol atau catatan...">
<div id="chips" style="display:flex;gap:6px;flex-wrap:wrap"></div>
</div>
</header>
<main><div class="grid" id="grid"></div><div class="empty" id="empty" hidden>
Belum ada setup yang tersimpan.</div></main>
<footer>Diambil otomatis dari halaman chart. Tiap frame disimpan ke database
(setups.db) dan folder arsip; yang tampil di sini salinan terbit untuk web.
Klik gambar untuk memperbesar, panah kiri/kanan untuk berpindah.</footer>
<div id="lb"><div class="nav l" data-step="-1"></div><div class="nav r" data-step="1"></div>
<img alt=""><div class="cap"></div></div>
<script>
const ITEMS = __DATA__;
const grid = document.getElementById('grid'), lb = document.getElementById('lb');
const lbImg = lb.querySelector('img'), lbCap = lb.querySelector('.cap');
let view = [], cur = -1, sym = '', q = '';
function fmtTime(s){{ const d = new Date(s); return d.toLocaleString('id-ID',
{{day:'2-digit',month:'short',hour:'2-digit',minute:'2-digit',timeZone:'Asia/Jakarta'}}) + ' WIB'; }}
// Prices must read like prices. The ledger stores full float precision, and a
// card that says "1.4966557142857142" is unusable at a glance -- the same
// formatter the setup chart uses keeps the archive consistent with the picture.
function fmt(v){{
  if (v == null || !isFinite(v)) return '-';
  return Math.abs(v) >= 1000
    ? v.toLocaleString('en-US', {{maximumFractionDigits: 2}})
    : String(+v.toFixed(v < 1 ? 5 : 4));
}}
function lv(it){{
  const parts = [];
  if (it.entry != null) parts.push('entry <b>' + fmt(it.entry) + '</b>');
  if (it.sl != null) parts.push('SL <b>' + fmt(it.sl_initial != null ? it.sl_initial : it.sl) + '</b>' + (it.be ? ' <span style="color:#9fb0cc">(BE &#8594; ' + fmt(it.sl_now) + ')</span>' : ''));
  const tp = [it.tp1, it.tp2, it.tp3].filter(v => v != null);
  if (tp.length) parts.push('TP <b>' + tp.map(fmt).join(' / ') + '</b>');
  return parts.length ? '<div class="lv">' + parts.join('') + '</div>' : '';
}}
function render(){{
  const list = ITEMS.filter(it =>
    (!sym || it.symbol === sym) &&
    (!q || (it.symbol + ' ' + (it.note||'')).toLowerCase().includes(q)));
  view = list; grid.innerHTML = '';
  document.getElementById('empty').hidden = list.length > 0;
  for (const it of list){{
    const c = document.createElement('div');
    c.className = 'card';
    c.innerHTML = '<img loading="lazy" src="' + it.img + '" alt="' + it.symbol + '">' +
      '<div class="meta"><div class="sym">' + it.symbol +
      '<span>' + fmtTime(it.created_at) + '</span></div>' + lv(it) +
      (it.note ? '<div class="note">' + it.note + '</div>' : '') + '</div>';
    c.onclick = () => open_(list.indexOf(it));
    grid.appendChild(c);
  }}
}}
function open_(i){{
  if (i < 0 || i >= view.length) return;
  cur = i; const it = view[i];
  lbImg.src = it.img; lbCap.textContent = it.symbol + ' · ' + fmtTime(it.created_at) +
    (it.note ? ' · ' + it.note : '');
  lb.classList.add('on');
}}
lb.onclick = e => {{
  const step = e.target.dataset.step;
  if (step) {{ open_(cur + (+step)); e.stopPropagation(); return; }}
  if (e.target === lb || e.target === lbImg) lb.classList.remove('on');
}};
document.addEventListener('keydown', e => {{
  if (!lb.classList.contains('on')) return;
  if (e.key === 'Escape') lb.classList.remove('on');
  if (e.key === 'ArrowRight') open_(cur + 1);
  if (e.key === 'ArrowLeft') open_(cur - 1);
}});
const syms = [...new Set(ITEMS.map(i => i.symbol))].sort();
const chips = document.getElementById('chips');
for (const s of syms){{
  const b = document.createElement('button');
  b.className = 'chip'; b.textContent = s; b.dataset.sym = s;
  b.onclick = () => {{
    sym = (sym === s) ? '' : s;
    [...chips.children].forEach(c => c.classList.toggle('on', c.dataset.sym === sym));
    render();
  }};
  chips.appendChild(b);
}}
document.getElementById('q').oninput = e => {{ q = e.target.value.toLowerCase(); render(); }};
render();
</script></body></html>
"""


def build(rows, img_for, days):
    items = []
    for r in rows:
        rel = img_for.get(r["id"])
        if not rel:
            continue
        items.append({
            "symbol": r["symbol"],
            "img": rel,
            "created_at": r["ts"].isoformat(),
            "source": r["source"],
            "entry": r["entry"], "sl": r["sl"],
            "tp1": r["tp1"], "tp2": r["tp2"], "tp3": r["tp3"],
            "note": r["note"] or "",
            "sl_now": r["sl_now"], "be": r["be_moved"] or 0,
            "sl_initial": r["sl_initial"] if r["sl_initial"] is not None else r["sl"],
        })
    if items:
        first, last = items[-1]["created_at"][:10], items[0]["created_at"][:10]
        span = "satu hari" if first == last else f"{first} - {last}"
    else:
        span = "kosong"
    data = json.dumps(items, ensure_ascii=False).replace("</", "<\\/")
    # PAGE is written with doubled braces so it can never collide with the two
    # __PLACEHOLDERS__ (a .format() call would also explode on every CSS brace).
    page = (PAGE.replace("\x00", "").replace("{{", "\x00").replace("}}", "\x01")
                .replace("\x00", "{").replace("\x01", "}"))
    page = page.replace("__DATA__", data).replace("__COUNT__", str(len(items)))
    page = page.replace("__SPAN__", html.escape(span))
    return page, items


def ensure_pillow() -> None:
    """Re-exec with an interpreter that can import Pillow.

    /usr/bin/python3 on this host has no Pillow, and the downscaler needs it.
    Without the re-exec the resize raised, was swallowed by the fallback, and
    every published frame stayed full size (2.1 MB for 55 frames) while the run
    still reported success -- a silent failure is worse than a loud one.
    """
    try:
        import PIL  # noqa: F401
        return
    except Exception:
        pass
    if os.environ.get("SETUPS_GALLERY_REEXEC") == "1":
        return  # already retried; the caller falls back to plain copy
    cands = [sys.executable, "/usr/bin/python3"]
    cands += [str(p) for p in sorted(
        Path.home().glob(".hermes/tools/python-*/bin/python3"))]
    cands += [str(p) for p in sorted(
        Path.home().glob(".hermes/installs/*/environments/*/venv/bin/python3"))]
    for exe in cands:
        if not exe or not os.path.isfile(exe):
            continue
        if os.path.realpath(exe) == os.path.realpath(sys.executable):
            continue
        try:
            ok = subprocess.run([exe, "-c", "import PIL"],
                                stdout=subprocess.DEVNULL,
                                stderr=subprocess.DEVNULL, timeout=30).returncode == 0
        except Exception:
            ok = False
        if ok:
            env = dict(os.environ, SETUPS_GALLERY_REEXEC="1")
            os.execve(exe, [exe, os.path.abspath(__file__)] + sys.argv[1:], env)


def main():
    ensure_pillow()
    ap = argparse.ArgumentParser()
    ap.add_argument("--days", type=int, default=14)
    ap.add_argument("--per-symbol", type=int, default=3,
                    help="publish at most N newest frames per symbol (default 3)")
    ap.add_argument("--dry-run", action="store_true")
    a = ap.parse_args()

    if not DB.is_file():
        print(f"setups_gallery: no database yet at {DB}")
        return 0
    rows = load_rows(a.days)
    if not rows:
        print("setups_gallery: nothing to publish")
        return 0
    # rows are newest-first, so keep the first N per symbol. Without this cap a
    # 24-symbol hourly capture adds ~840 KB of PNG to git every day; the ledger
    # keeps every row, the public gallery only needs the last few frames each.
    if a.per_symbol > 0:
        seen = {}
        kept = []
        for r in rows:
            n = seen.get(r["symbol"], 0)
            if n < a.per_symbol:
                kept.append(r)
                seen[r["symbol"]] = n + 1
        rows = kept
    img_for, made, removed, derr = publish_images(rows, a.dry_run)
    page, items = build(rows, img_for, a.days)
    out_html = DOCS / "setups.html"
    out_json = DOCS / "setups.json"
    changed = False
    if not out_html.is_file() or out_html.read_text() != page:
        if not a.dry_run:
            out_html.write_text(page)
        changed = True
    # No wall-clock timestamp here: a "generated_at: now()" field made the file
    # differ on every run, so sync_repo committed docs/setups.json every single
    # hour even when no setup had been captured.
    payload = json.dumps({"newest_at": items[0]["created_at"] if items else None,
                          "count": len(items), "items": items},
                         ensure_ascii=False, indent=1)
    if not out_json.is_file() or out_json.read_text() != payload:
        if not a.dry_run:
            out_json.write_text(payload)
        changed = True
    print(f"setups_gallery: {len(items)} frame ({a.days} hari) "
          f"img+{made} -{removed} html={'updated' if changed else 'same'}"
          f"{' [dry-run]' if a.dry_run else ''}")
    if derr:
        print(f"setups_gallery: WARNING {len(derr)} frame tidak bisa diperkecil "
              f"(disimpan ukuran penuh): {derr[0]}", file=sys.stderr)
        return 1 if len(derr) == made else 0
    return 0


if __name__ == "__main__":
    sys.exit(main())
