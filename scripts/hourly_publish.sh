#!/usr/bin/env bash
# Hourly publish: record this hour into the web log, rebuild the dashboard,
# and push it to the public page. Runs at :10 so the :00 scan's feed is on disk.
#
# The dashboard must be rebuilt BEFORE the push -- sync_repo.sh only mirrors
# whatever dashboard.html currently holds, so a stale build would publish a
# page that is missing the newest hour (this exact mistake shipped once:
# a build was verified in /tmp while the published copy stayed old).
set -euo pipefail
export PATH="$HOME/.local/bin:$PATH"
S="$HOME/.hermes/scripts"

/usr/bin/python3 "$S/hourly_log.py"
/usr/bin/python3 "$S/econ_calendar.py" || true
# econ_results.py feeds the "Laporan Makro" pill row (actual vs forecast).
# It was added next to the calendar but nothing ever invoked it, so the
# panel sat on a week-old cache while econ_events.json moved hourly.
/usr/bin/python3 "$S/econ_results.py" || true
# macro_news.py fills the news rail in the overview column that replaced
# the iframe chart. Same cadence as the calendar: an hourly headline list
# is the point, and a failure must not stop the dashboard rebuild.
/usr/bin/python3 "$S/macro_news.py" || true
/usr/bin/python3 "$S/dashboard.py"

# NO sync_repo.sh here, deliberately.
#
# This job used to publish at :10. But the only thing that ever CLOSES a trade is
# paper_tick.py, which runs on an "every 60m" interval and drifts later by ~1 min
# per hour (:23 -> :37 across 11 Dec). So publishing at a fixed :10 meant pushing
# a build made BEFORE that hour's settlement -- the ring was permanently one tick
# behind the ledger (page 46,4% / n=338 vs ledger 47,1% / n=342 on 11 Dec).
#
# paper_tick.py now rebuilds and publishes itself, right after it settles, so the
# publisher always follows the writer and no fixed minute can drift out of sync.
# This job is kept only for the hourly log row (which needs the :00 scan feed on
# disk) and the macro calendar; it must not push, or it would overwrite the fresh
# page with a pre-settlement one every hour.
echo "hourly log refreshed (publish happens in paper_tick)"
