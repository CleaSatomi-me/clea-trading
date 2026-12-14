#!/usr/bin/env python3
"""Backfill design stop (sl_initial) for archive rows saved before it existed.

Until now the archive stored whatever `sl` the ledger held at capture time. After
TP1 the ledger rewrites that stop to breakeven, so 22 early frames were filed
with sl == entry: the picture is fine, the numbers beside it are not the setup.

This walks the ledger (open + closed, matched by symbol) and fills sl_initial /
be_moved for rows where sl equals the entry. It never touches `sl` itself, so the
gallery keeps describing the same chart it always showed; it only restores the
stop the trade was designed with.

Idempotent: rows that already carry sl_initial are skipped.
"""
import json
import os
import sqlite3
from pathlib import Path

HERMES = Path(os.path.expanduser("~/.hermes"))
LEDGER = HERMES / "cache" / "paper" / "ledger.json"
DB = HERMES / "cache" / "setups" / "setups.db"


def main():
    con = sqlite3.connect(DB)
    con.execute("ALTER TABLE setups ADD COLUMN sl_initial REAL") if "sl_initial" not in {
        r[1] for r in con.execute("PRAGMA table_info(setups)")} else None
    led = json.loads(LEDGER.read_text())
    by_sym = {}
    for p in (led.get("open") or []) + (led.get("closed") or []):
        sym = p.get("symbol")
        if not sym:
            continue
        # newest open wins; closed rows only fill symbols with no open leg
        key = (p.get("status") == "open", float(p.get("opened_at") or 0))
        if sym not in by_sym or key > by_sym[sym][0]:
            by_sym[sym] = (key, p)

    fixed = skipped = 0
    for rid, sym, entry, sl, sl_now, be, sli in con.execute(
            "SELECT id,symbol,entry,sl,sl_now,be_moved,sl_initial FROM setups"):
        if sli is not None:
            skipped += 1
            continue
        pos = (by_sym.get(sym) or (None, {}))[1]
        cand = pos.get("sl_initial")
        # Only restore when this row is clearly the breakeven case: the stop
        # stored equals the entry. Otherwise `sl` IS the design stop already.
        if cand is not None and entry is not None and sl is not None and abs(sl - entry) < 1e-9:
            con.execute(
                "UPDATE setups SET sl_initial=?, be_moved=1, sl_now=? WHERE id=?",
                (cand, sl_now if sl_now is not None else sl, rid))
            fixed += 1
        else:
            con.execute("UPDATE setups SET sl_initial=? WHERE id=?",
                        (sli if sli is not None else sl, rid))
    con.commit()
    print(f"backfill: {fixed} restored, {skipped} already set, "
          f"{con.execute('SELECT COUNT(*) FROM setups').fetchone()[0]} total")
    con.close()


if __name__ == "__main__":
    main()
