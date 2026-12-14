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
        # A manual, text-only entry has no file: it is still a real archive row
        # and the gallery renders it as a placeholder card. Only rows whose file
        # vanished are skipped below.
        if r["path"] and not Path(r["path"]).is_file():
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
        if not r["path"]:
            continue          # text-only row: nothing to publish, still listed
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
.card .ph{{width:100%;aspect-ratio:900/520;background:
repeating-linear-gradient(135deg,#141a25 0 12px,#111722 12px 24px);
display:flex;align-items:center;justify-content:center;
color:#4b5769;font-size:11px;letter-spacing:.4px}}
.card .ph::after{{content:"tanpa gambar"}}
.meta{{padding:9px 11px 11px}}
.sym{{font-weight:650;font-size:13px;display:flex;justify-content:space-between;gap:8px}}
.sym span{{color:var(--dim);font-weight:400;font-size:11px}}
.lv{{color:var(--dim);font-size:11.5px;margin-top:4px;display:flex;flex-wrap:wrap;gap:0 10px}}
.lv b{{color:var(--tx);font-weight:550}}
.note{{color:var(--dim);font-size:11px;margin-top:5px;font-style:italic}}
.empty{{color:var(--dim);padding:40px 0;text-align:center}}
/* View options. A phone wants small cards and one column; a wide screen wants
   the opposite. These are pure CSS width switches so switching never re-renders
   the images (no flicker, no extra bandwidth). */
.grid.s{{grid-template-columns:repeat(auto-fill,minmax(176px,1fr))}}
.grid.l{{grid-template-columns:repeat(auto-fill,minmax(430px,1fr))}}
.grid.list{{grid-template-columns:1fr}}
.grid.list .card{{display:flex;gap:12px;align-items:flex-start}}
.grid.list .card img{{width:210px;flex:0 0 210px}}
@media(max-width:600px){{.grid.list .card img{{width:118px;flex-basis:118px}}}}
.badge{{display:inline-block;font-size:10px;padding:1px 6px;border-radius:6px;
border:1px solid var(--line);color:var(--dim)}}
.badge.local{{border-color:#7a5c00;color:#ffc043}}
button.ctl,select.ctl{{background:#10151e;color:var(--dim);border:1px solid var(--line);
border-radius:8px;padding:6px 10px;font-size:12.5px;cursor:pointer;font-family:inherit}}
select.ctl{{cursor:pointer}}
button.ctl.on{{background:#1b2a45;border-color:var(--acc);color:#fff}}
button.ctl:hover,select.ctl:hover{{border-color:#3a4a66}}
#add{{background:#1b2a45;border-color:var(--acc);color:#fff;font-weight:600}}
button.ctl.del{{padding:1px 7px;font-size:11px}}
#form{{position:fixed;inset:0;background:rgba(0,0,0,.86);display:none;z-index:60;
overflow:auto;padding:18px 12px}}
#form.on{{display:block}}
#form .box{{max-width:540px;margin:0 auto;background:var(--card);border:1px solid var(--line);
border-radius:14px;padding:16px}}
#form h2{{margin:0 0 10px;font-size:15px}}
#form label{{display:block;font-size:11.5px;color:var(--dim);margin:10px 0 3px}}
#form input,#form select,#form textarea{{width:100%;box-sizing:border-box;background:#10151e;
color:var(--tx);border:1px solid var(--line);border-radius:8px;padding:7px 9px;
font-size:13px;font-family:inherit}}
#form .row2{{display:grid;grid-template-columns:1fr 1fr;gap:10px}}
#form .acts{{display:flex;gap:8px;margin-top:15px;flex-wrap:wrap}}
#form .acts button{{flex:1 1 auto;padding:9px 12px;border-radius:9px;font-size:13px;
background:#10151e;color:var(--tx);border:1px solid var(--line);cursor:pointer;font-family:inherit}}
#form .acts .prim{{background:#1b2a45;border-color:var(--acc);color:#fff;font-weight:600}}
#form .hint{{color:var(--dim);font-size:11.5px;margin:0 0 4px;line-height:1.5}}
#form .drop{{border:1px dashed var(--line);border-radius:10px;padding:14px;text-align:center;
color:var(--dim);font-size:12px;cursor:pointer}}
#form .drop:hover{{border-color:var(--acc);color:var(--tx)}}
#form img.prev{{max-width:100%;border-radius:8px;margin-top:8px;display:none}}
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
<button id="add" class="ctl" type="button">+ Tambah</button>
</div>
<div class="bar">
<div id="chips" style="display:flex;gap:6px;flex-wrap:wrap"></div>
</div>
<div class="bar">
<select id="sort" class="ctl" aria-label="Urutan">
<option value="new">Terbaru</option><option value="old">Terlama</option>
<option value="sym">Simbol A-Z</option></select>
<select id="src" class="ctl" aria-label="Sumber">
<option value="">Semua sumber</option><option value="v2">v2</option>
<option value="v3">v3 shadow</option><option value="manual">manual</option>
<option value="local">lokal (belum terbit)</option></select>
<select id="day" class="ctl" aria-label="Rentang">
<option value="0">Semua hari</option><option value="1">Hari ini</option>
<option value="3">3 hari</option><option value="7">7 hari</option></select>
<button id="be" class="ctl" type="button">Hanya BE</button>
<button id="view" class="ctl" type="button">Daftar</button>
<span style="display:flex;gap:4px">
<button class="ctl sz" type="button" data-sz="s">S</button>
<button class="ctl sz" type="button" data-sz="m">M</button>
<button class="ctl sz" type="button" data-sz="l">L</button></span>
</div>
</header>
<main><div class="grid m" id="grid"></div><div class="empty" id="empty" hidden>
Belum ada setup yang tersimpan.</div></main>
<footer>Diambil otomatis dari halaman chart. Tiap frame disimpan ke database
(setups.db) dan folder arsip; yang tampil di sini salinan terbit untuk web.
Klik gambar untuk memperbesar, panah kiri/kanan untuk berpindah.</footer>
<div id="form"><div class="box">
<h2>Tambah arsip setup</h2>
<p class="hint">Halaman ini statis, jadi arsip baru ditulis lewat skrip di mesin
(<code>setup_add.py</code>). Isi form, tekan <b>Buat perintah</b>, lalu kirim
barisnya ke Clea di chat — hasilnya muncul di sini setelah sync berikutnya.</p>
<div class="row2">
<div><label>Simbol</label><input id="f-sym" placeholder="BTC-USDT"></div>
<div><label>Arah</label><select id="f-side"><option value="short">short</option>
<option value="long">long</option></select></div>
</div>
<div class="row2">
<div><label>Entry</label><input id="f-entry" placeholder="0"></div>
<div><label>SL (awal)</label><input id="f-sl" placeholder="0"></div>
</div>
<div class="row2">
<div><label>TP1</label><input id="f-tp1" placeholder="0"></div>
<div><label>TP2</label><input id="f-tp2" placeholder="0"></div>
</div>
<div class="row2">
<div><label>TP3</label><input id="f-tp3" placeholder="0"></div>
<div><label>Sumber</label><select id="f-src"><option value="manual">manual</option>
<option value="discretionary">discretionary</option></select></div>
</div>
<label>Catatan</label><input id="f-note" placeholder="alasan masuk, konteks...">
<label>Gambar (opsional)</label>
<div class="drop" id="f-drop">Klik untuk pilih PNG/JPG — atau tanpa gambar,
arsip dicatat sebagai setup teks.</div>
<input id="f-file" type="file" accept="image/png,image/jpeg" hidden>
<img class="prev" id="f-prev" alt="pratinjau">
<div class="acts">
<button type="button" class="prim" id="f-make">Buat perintah</button>
<button type="button" id="f-copy" style="display:none">Salin</button>
<button type="button" class="prim" id="f-tg" style="display:none">Kirim ke Clea</button>
<button type="button" id="f-close">Tutup</button>
</div>
<label id="f-out-l" style="display:none">Perintah untuk Clea</label>
<textarea id="f-out" rows="4" style="display:none" readonly></textarea>
</div></div>
<div id="lb"><div class="nav l" data-step="-1"></div><div class="nav r" data-step="1"></div>
<img alt=""><div class="cap"></div></div>
<script>
const ITEMS = __DATA__;
const grid = document.getElementById('grid'), lb = document.getElementById('lb');
const lbImg = lb.querySelector('img'), lbCap = lb.querySelector('.cap');
let view = [], cur = -1, sym = '', q = '';
let sortSel = 'new', srcSel = '', daySel = 0, beOnly = false;
// Sort order survives a reload; view size/mode too. All local, no server.
try {{
  const st = JSON.parse(localStorage.getItem('clea_arsip') || '{{}}');
  if (st.sort) sortSel = st.sort;
  if (st.sz) document.getElementById('grid').className = 'grid ' + st.sz;
  if (st.list) document.getElementById('grid').classList.add('list');
}} catch (e) {{}}
function savePrefs(){{
  try {{
    const g = document.getElementById('grid');
    localStorage.setItem('clea_arsip', JSON.stringify({{
      sort: sortSel,
      sz: g.classList.contains('s') ? 's' : (g.classList.contains('l') ? 'l' : 'm'),
      list: g.classList.contains('list'),
    }}));
  }} catch (e) {{}}
}}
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
// One place decides what the grid shows: symbol chip, text query, source,
// date range, "only BE" and sort order all combine here. Keeping it in a single
// filter means the lightbox `view` list always matches the visible cards.
function visible(){{
  const now = Date.now(), dayMs = 86400000;
  let list = ITEMS.filter(it =>
    (!sym || it.symbol === sym) &&
    (!srcSel || (srcSel === 'local' ? it.local : it.source === srcSel)) &&
    (!beOnly || it.be) &&
    (!daySel || (now - new Date(it.created_at).getTime()) <= daySel * dayMs) &&
    (!q || (it.symbol + ' ' + (it.note||'')).toLowerCase().includes(q)));
  if (sortSel === 'old') list = list.slice().reverse();
  else if (sortSel === 'sym') list = list.slice().sort((a,b) =>
    a.symbol.localeCompare(b.symbol) || (a.created_at < b.created_at ? 1 : -1));
  return list;
}}
function render(){{
  const list = visible();
  view = list; grid.innerHTML = '';
  document.getElementById('empty').hidden = list.length > 0;
  for (const it of list){{
    const c = document.createElement('div');
    c.className = 'card';
    c.innerHTML = (it.img
        ? '<img loading="lazy" src="' + it.img + '" alt="' + it.symbol + '">'
        : '<div class="ph" aria-hidden="true"></div>') +
      '<div class="meta"><div class="sym">' + it.symbol +
      '<span>' + fmtTime(it.created_at) + '</span></div>' +
      '<div class="lv" style="gap:4px">' +
      '<span class="badge">' + (it.source || 'manual') + '</span>' +
      (it.be ? '<span class="badge">BE</span>' : '') +
      (it.local ? '<span class="badge local">lokal</span>' : '') +
      '</div>' + lv(it) +
      (it.note ? '<div class="note">' + it.note + '</div>' : '') +
      (it.local ? '<button class="ctl del" type="button">hapus</button>' : '') +
      '</div>';
    const del = c.querySelector('.del');
    if (del) del.onclick = ev => {
      ev.stopPropagation();
      alert('Hapus arsip id ' + it.id + ': jalankan di chat\\nsetup_del.py --id ' + it.id);
    };
    c.onclick = () => open_(list.indexOf(it));
    grid.appendChild(c);
  }}
}}
function open_(i){{
  if (i < 0 || i >= view.length) return;
  cur = i; const it = view[i];
  // A text-only setup has no picture: hide the img so the caption (which carries
  // the levels) is what the lightbox shows, instead of a broken image icon.
  lbImg.style.display = it.img ? '' : 'none';
  if (it.img) lbImg.src = it.img; else lbImg.removeAttribute('src');
  lbCap.innerHTML = '<b>' + it.symbol + '</b> · ' + fmtTime(it.created_at) +
    (it.note ? ' · ' + it.note : '') +
    (it.img ? '' : lv(it));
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

// ---- view options -------------------------------------------------------
const sortEl = document.getElementById('sort'), srcEl = document.getElementById('src');
const dayEl = document.getElementById('day'), beBtn = document.getElementById('be');
const viewBtn = document.getElementById('view'), gridEl = document.getElementById('grid');
sortEl.value = sortSel;
sortEl.onchange = () => {{ sortSel = sortEl.value; render(); }};
srcEl.onchange = () => {{ srcSel = srcEl.value; render(); }};
dayEl.onchange = () => {{ daySel = +dayEl.value; render(); }};
beBtn.onclick = () => {{
  beOnly = !beOnly;
  beBtn.classList.toggle('on', beOnly);
  render();
}};
viewBtn.onclick = () => {{
  const list = gridEl.classList.toggle('list');
  viewBtn.classList.toggle('on', list);
  viewBtn.textContent = list ? 'Grid' : 'Daftar';
  savePrefs();
}};
for (const b of document.querySelectorAll('.sz')) {{
  b.classList.toggle('on', gridEl.classList.contains(b.dataset.sz));
  b.onclick = () => {{
    gridEl.classList.remove('s', 'm', 'l');
    gridEl.classList.add(b.dataset.sz);
    for (const x of document.querySelectorAll('.sz')) x.classList.toggle('on', x === b);
    savePrefs();
  }};
}}
if (gridEl.classList.contains('list')) {{ viewBtn.classList.add('on'); viewBtn.textContent = 'Grid'; }}

// ---- add a manual archive entry ----------------------------------------
// The page is static (GitHub Pages, no backend), so "add" cannot POST anywhere.
// It composes the exact command instead: one line the user can paste into chat,
// which Clea runs as `setup_add.py`. That keeps a single writer for the archive
// (the script, with its validation) instead of inventing a second data path.
const form = document.getElementById('form'), fFile = document.getElementById('f-file');
const fPrev = document.getElementById('f-prev'), fDrop = document.getElementById('f-drop');
const fOut = document.getElementById('f-out'), fOutL = document.getElementById('f-out-l');
const fCopy = document.getElementById('f-copy');
let fData = '';   // data URL of the attached image, if any
document.getElementById('add').onclick = () => {{ form.classList.add('on');
  document.getElementById('f-sym').focus(); }};
document.getElementById('f-close').onclick = () => {{ form.classList.remove('on'); fOutL.style.display = 'none'; fOut.style.display = 'none'; fCopy.style.display = 'none'; document.getElementById('f-tg').style.display = 'none'; }};
fDrop.onclick = () => fFile.click();
fFile.onchange = () => {{
  const f = fFile.files && fFile.files[0];
  if (!f) return;
  if (f.size > 4 * 1024 * 1024) {{ alert('Gambar terlalu besar (maks 4 MB).'); return; }}
  const r = new FileReader();
  r.onload = () => {{
    fData = String(r.result);
    fPrev.src = fData; fPrev.style.display = 'block';
    fDrop.textContent = f.name + ' (' + Math.round(f.size / 1024) + ' KB) — klik untuk ganti';
  }};
  r.readAsDataURL(f);
}};
document.getElementById('f-make').onclick = () => {{
  const g = id => (document.getElementById(id).value || '').trim();
  const sym = g('f-sym').toUpperCase();
  if (!/^[A-Z0-9]+-USDT$/.test(sym)) {{ alert('Simbol harus format BTC-USDT.'); return; }}
  const num = id => {{ const v = parseFloat(g(id)); return isFinite(v) ? v : null; }};
  const entry = num('f-entry'), sl = num('f-sl');
  const tp = ['f-tp1', 'f-tp2', 'f-tp3'].map(num);
  if (entry == null || sl == null) {{ alert('Entry dan SL wajib diisi.'); return; }}
  if (entry === sl) {{ alert('Entry dan SL tidak boleh sama.'); return; }}
  if (!tp.some(v => v != null)) {{ alert('Isi minimal TP1.'); return; }}
  const cmd = ['setup_add.py', '--symbol ' + sym, '--side ' + g('f-side'),
    '--entry ' + entry, '--sl ' + sl,
    ...[0, 1, 2].map(k => tp[k] == null ? '' : '--tp' + (k + 1) + ' ' + tp[k]),
    '--source ' + g('f-src'),
    g('f-note') ? '--note ' + JSON.stringify(g('f-note')) : '',
    fData ? '--image "TEMPANG" ' : ''].filter(Boolean).join(' ');
  const NL = String.fromCharCode(10);
  const payload = 'Tambah arsip setup:' + NL + '```' + NL + cmd + NL + '```' +
    (fData ? NL + '(lampiran gambar menyusul di chat)' : '');
  fOut.value = payload; fOutL.style.display = 'block'; fOut.style.display = 'block';
  fCopy.style.display = 'inline-block';
  fCopy.onclick = () => {{ fOut.select(); document.execCommand('copy'); fCopy.textContent = 'Tersalin'; }};
  // One-tap path: open Telegram with the command already typed, so the user
  // only presses Send. Telegram pre-fills `text` on t.me links via ?text=.
  const tg = document.getElementById('f-tg');
  tg.style.display = 'inline-block';
  tg.onclick = () => {{
    const url = 'https://t.me/gagacutrade_bot?text=' + encodeURIComponent(payload);
    window.open(url, '_blank', 'noopener');
  }};
}};
render();
</script></body></html>
"""


def build(rows, img_for, days):
    items = []
    for r in rows:
        rel = img_for.get(r["id"])
        # rel is empty for a text-only manual setup: keep it with img=None so the
        # page can render a placeholder instead of losing the entry entirely.
        items.append({
            "id": r["id"],
            "symbol": r["symbol"],
            "img": rel,
            # Text-only manual setups have no published picture; the page draws a
            # placeholder card from the levels instead of hiding the entry.
            "local": 1 if (not r["path"]) else 0,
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
