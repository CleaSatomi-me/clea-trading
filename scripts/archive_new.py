#!/usr/bin/env python3
"""Archive the setup of every position that was just opened.

Called by paper_tick.py right after a batch is opened. Keep it strictly
best-effort: a failed screenshot must never fail or delay the trade, so this
exits 0 even when nothing is captured and reports through stderr instead.

Why it regenerates the page first: setup.html embeds the ledger it was rendered
from. A page built before the new position existed simply has no tab for it, and
the capture would then archive the wrong symbol -- the same class of bug as
screenshotting a chart without its levels.

Usage:
    archive_new.py            # every currently open position
    archive_new.py BTC-USDT   # only the named symbols
"""
import importlib.util
import json
import os
import subprocess
import sys
import time
from pathlib import Path

HOME = Path(os.path.expanduser("~"))
SCRIPTS = HOME / ".hermes" / "scripts"
PAGE = HOME / ".hermes" / "cache" / "setup.html"
LEDGER = HOME / ".hermes" / "cache" / "paper" / "ledger.json"
LOG = HOME / ".hermes" / "cache" / "setups" / "archive_new.log"


def reload_script(name: str):
    """Import a sibling script by path (no package, no install)."""
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def log(msg: str) -> None:
    LOG.parent.mkdir(parents=True, exist_ok=True)
    with open(LOG, "a") as f:
        f.write(f"{time.strftime('%Y-%m-%d %H:%M:%S')} {msg}\n")


def main(argv):
    wanted = [a.strip().upper() for a in argv if a.strip()]
    try:
        page = reload_script("setup_page")
        page.render(str(PAGE), page.LIB)
    except Exception as exc:
        print(f"archive_new: setup page build failed: {exc}", file=sys.stderr)
        log(f"page build failed: {exc}")
        return 0  # never block the trade

    try:
        shot = reload_script("setup_shot")
    except Exception as exc:
        print(f"archive_new: cannot import setup_shot: {exc}", file=sys.stderr)
        log(f"import failed: {exc}")
        return 0

    # Pillow lives only in one venv on this host. setup_shot can re-exec itself,
    # but this process imports it directly, so switch interpreter here first --
    # otherwise every capture dies with "No module named 'PIL'" and the archive
    # silently stays empty (found exactly that way on the first live run).
    try:
        import PIL  # noqa: F401
    except Exception:
        pass
    else:
        return _capture(shot, wanted)

    if os.environ.get("ARCHIVE_NEW_REEXEC") != "1":
        import shutil
        cands = [sys.executable, shutil.which("python3"), "/usr/bin/python3"]
        cands += [str(p) for p in sorted(HOME.glob(".hermes/installs/*/environments/*/venv/bin/python3"))]
        for exe in cands:
            if not exe or os.path.realpath(exe) == os.path.realpath(sys.executable):
                continue
            try:
                ok = subprocess.run([exe, "-c", "import PIL, numpy, sqlite3"],
                                    stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, timeout=25).returncode == 0
            except Exception:
                ok = False
            if ok:
                os.execve(exe, [exe, os.path.abspath(__file__)] + sys.argv[1:],
                          dict(os.environ, ARCHIVE_NEW_REEXEC="1"))

    print("archive_new: no interpreter with Pillow found", file=sys.stderr)
    log("no interpreter with Pillow")
    return 0


def _capture(shot, wanted):
    try:
        positions = shot.load_open_positions()
    except Exception as exc:
        print(f"archive_new: cannot load positions: {exc}", file=sys.stderr)
        return 0

    if not wanted:
        wanted = list(positions.keys())
    wanted = [s for s in wanted if s in positions]
    if not wanted:
        log("nothing to archive (no open position matched)")
        return 0

    conn = shot.db_connect()
    stored, failed = 0, []
    try:
        for sym in wanted:
            try:
                res = shot.shoot(sym, positions, "auto: trade opened", conn)
                if res.get("status") == "stored":
                    stored += 1
            except Exception as exc:
                failed.append(f"{sym}: {exc}")
    finally:
        try:
            conn.close()
        except Exception:
            pass

    log(f"stored={stored} failed={len(failed)}"
        + (f" ({'; '.join(failed[:3])})" if failed else ""))
    if stored or failed:
        print(f"archive_new: {stored} setup tersimpan"
              + (f", {len(failed)} gagal" if failed else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
