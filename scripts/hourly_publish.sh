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
/usr/bin/python3 "$S/dashboard.py"
"$S/sync_repo.sh" "log: hourly entry $(TZ=Asia/Jakarta date '+%d-%m %H:00 WIB')"
