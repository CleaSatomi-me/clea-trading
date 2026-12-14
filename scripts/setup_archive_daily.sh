#!/usr/bin/env bash
# Nightly setup archive: one chart frame per open position, then republish the
# gallery page. Silent on success except one summary line (no_agent delivers
# stdout verbatim), so keep the output short.
set -uo pipefail
PY=/usr/bin/python3
S="$HOME/.hermes/scripts"
LOG="$HOME/.hermes/cache/setups/cron.log"
mkdir -p "$HOME/.hermes/cache/setups"

out=$("$PY" "$S/setup_shot.py" --all-open --note "arsip harian" 2>&1)
rc=$?
echo "== $(date '+%F %T %Z') ==" >>"$LOG"
printf '%s\n' "$out" >>"$LOG"

saved=$(printf '%s\n' "$out" | grep -c ": saved ")
failed=$(printf '%s\n' "$out" | grep -c ": FAILED")
"$PY" "$S/setups_gallery.py" >>"$LOG" 2>&1

if [ "$rc" -ne 0 ] && [ "$saved" -eq 0 ]; then
    echo "Arsip setup GAGAL: 0 frame tersimpan ($failed gagal). Log: $LOG"
    exit 1
fi
echo "Arsip setup: $saved frame tersimpan, $failed gagal."
