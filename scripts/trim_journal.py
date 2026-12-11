#!/usr/bin/env python3
"""Trim the JURNAL HARIAN section of long_term.md to the newest N entries.

long_term.md is read first on every fresh session, so it must stay small.
Full history lives in memory/diary/<date>.md; the journal here is only a
rolling bridge for the last few days of context.
"""

import os
import re
import sys

PATH = os.path.expanduser("~/.hermes/memory/long_term.md")
HEAD = "## JURNAL HARIAN"
KEEP = 3
MAX_LINE = 700
NOTE = "*(entri lebih lama ada di memory/diary/ — bagian ini hanya jendela bergulir)*"

def main(keep=KEEP):
    with open(PATH, encoding="utf-8") as f:
        text = f.read()

    lines = text.split("\n")
    try:
        start = lines.index(HEAD)
    except ValueError:
        print("JURNAL HARIAN tidak ditemukan", file=sys.stderr)
        return 1

    # Section runs until the next "## " heading or EOF.
    end = len(lines)
    for i in range(start + 1, len(lines)):
        if lines[i].startswith("## "):
            end = i
            break

    body = lines[start + 1:end]
    bullets = [ln for ln in body if ln.startswith("- ")]
    other = [ln for ln in body if not ln.startswith("- ") and ln.strip() and ln.strip() != NOTE]

    before = len(bullets)
    if before <= keep:
        print(f"jurnal: {before} entri, tidak perlu dipangkas")
        return 0

    kept = bullets[-keep:]
    # long_term.md is loaded on every fresh session; a diary entry duplicated in
    # full here is pure cost. Full text lives in memory/diary/<date>.md, so each
    # kept line is clipped to a bridge summary.
    capped = []
    for ln in kept:
        if len(ln) > MAX_LINE:
            capped.append(ln[:MAX_LINE].rstrip(" ,;—") + " … [lengkap: diary]")
        else:
            capped.append(ln)
    kept = capped
    new_section = [""] + [NOTE, ""] + kept + [""]
    lines[start + 1:end] = new_section

    tmp = PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write("\n".join(lines))
    os.replace(tmp, PATH)

    print(f"jurnal: {before} -> {keep} entri ({len(other)} baris lain dipertahankan)")
    return 0

if __name__ == "__main__":
    k = int(sys.argv[1]) if len(sys.argv) > 1 else KEEP
    sys.exit(main(k))
