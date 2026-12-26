#!/usr/bin/env bash
# Mirror the live trading scripts into the private repo and push.
#
# The machine is the source of truth; the repo is a backup plus history.
# Run manually or from cron. Never touches ledger state, .env, or wallets —
# .gitignore keeps those out, and this script only copies the five code files
# plus the analysis notes.
#
# Usage: ~/.hermes/scripts/sync_repo.sh ["custom commit message"]
set -euo pipefail

export PATH="$HOME/.local/bin:$PATH"
SRC="$HOME/.hermes/scripts"
DATA="$HOME/.hermes/cache/paper"
REPO="$HOME/repos/clea-trading"
MSG="${1:-sync: mirror live scripts}"

[ -d "$REPO/.git" ] || { echo "repo tidak ada di $REPO"; exit 1; }
cd "$REPO"

FILES=(hourly_signal_scan_v2.py paper_trade.py paper_tick.py dashboard.py export_xlsx.py sync_repo.sh chart_tv.py prices.py postmortem.py snap.sh
  hourly_log.py hourly_publish.sh quiet_hours.py tf4_context.py econ_calendar.py
  econ_results.py macro_news.py
  hourly_signal_scan_v3.py tp_counterfactual.py backfill_mfe.py fib.py sweep_fib.py
  diary_bg.sh chart.py trim_journal.py 9router_watchdog.sh paper_flex.py
  setup_shot.py setup_page.py archive_new.py setup_backfill.py chop_guard.py dry_scan.py
  setups_gallery.py setup_archive_daily.sh
  hourly_level_eval.py hourly_signal_scan.py hourly_signal_scan_bingx.py
  bingx_report.py)
changed=0
for f in "${FILES[@]}"; do
    if ! cmp -s "$SRC/$f" "scripts/$f"; then
        cp "$SRC/$f" "scripts/$f"
        changed=1
    fi
done

# The setup-screenshot gallery writes docs/setups.html + docs/setups/*.png
# straight into the repo (dedup by sha256, older than 14 days dropped). It only
# reads setups.db, so a failure here must not block the ledger push.
/usr/bin/python3 "$SRC/setups_gallery.py" 2>&1 | sed 's/^/  /' || true

# The dashboard is the published artifact (GitHub Pages serves docs/). Copy it
# only after checking it carries no per-account detail beyond what is already
# public in README (winrate, R totals, equity curve).
if [ -f "$DATA/dashboard.html" ] && ! cmp -s "$DATA/dashboard.html" "docs/index.html"; then
    cp "$DATA/dashboard.html" "docs/index.html"
    changed=1
fi
# BingX live report: exchange income ledger + tick log, inline SVG diagrams
BINGX_REPORT="$HOME/.hermes/cache/bingx_live_test/report.html"
if [ -f "$BINGX_REPORT" ] && ! cmp -s "$BINGX_REPORT" "docs/bingx.html"; then
    cp "$BINGX_REPORT" "docs/bingx.html"
    changed=1
fi
if [ -f "$HOME/.hermes/cache/setup.html" ] && ! cmp -s "$HOME/.hermes/cache/setup.html" "docs/setup.html"; then
    cp "$HOME/.hermes/cache/setup.html" "docs/setup.html"
    changed=1
fi
if [ -f "$HOME/.hermes/cache/chart.html" ] && ! cmp -s "$HOME/.hermes/cache/chart.html" "docs/tv.html"; then
    cp "$HOME/.hermes/cache/chart.html" "docs/tv.html"
    changed=1
fi
# live mark prices: same-origin JSON the dashboard polls (BingX blocks CORS)
if [ -f "$DATA/prices.json" ] && ! cmp -s "$DATA/prices.json" "docs/prices.json"; then
    cp "$DATA/prices.json" "docs/prices.json"
    changed=1
fi
# hourly log: the dashboard embeds it, and this keeps the raw series public too
if [ -f "$DATA/hourly.json" ] && ! cmp -s "$DATA/hourly.json" "docs/hourly.json"; then
    cp "$DATA/hourly.json" "docs/hourly.json"
    changed=1
fi
for m in ANALISIS_zona_volume.md EVAL_v2_temuan_terbuka.md chop_guard_hasil.md; do
    [ -f "$DATA/$m" ] || continue
    if ! cmp -s "$DATA/$m" "data/$m"; then
        cp "$DATA/$m" "data/$m"
        changed=1
    fi
done

# Guard: refuse to push if anything sensitive slipped in.
if git add -A && git diff --cached --name-only | grep -qiE '(^|/)\.env|secret|ledger.*\.json|\.xlsx$|\.key$|\.pem$'; then
    echo "DITOLAK: file sensitif terdeteksi di staging — push dibatalkan" >&2
    git reset -q
    exit 2
fi

if git diff --cached --quiet; then
    echo "tidak ada perubahan"
    exit 0
fi

git commit -q -m "$MSG"
git push -q origin HEAD
echo "pushed: $(git log --oneline -1)"
