#!/usr/bin/env bash
# 9router watchdog.
#
# Why this exists: as of 2026-12-10 Hermes routes ALL model traffic through the
# local 9router gateway (http://127.0.0.1:20128). If that process dies, every
# agent turn fails with a connection error and there is no automatic recovery —
# the gateway has no supervisor of its own when started with nohup.
#
# This script is cheap and idempotent: it checks /api/health and only starts the
# gateway when the health check fails. Safe to run every few minutes from cron.
#
# Deliberately NOT using `set -e`: a failed curl must not abort before the
# restart branch, and a failed start must still exit non-zero so cron surfaces it.
set -uo pipefail

export PATH="/home/hermes/.hermes/tools/node-26.12.1-linux-x64/bin:$PATH"
PORT="${PORT:-20128}"
LOG="/tmp/9router-watchdog.log"
LOCK="/tmp/9router-watchdog.lock"

stamp() { date '+%Y-%m-%d %H:%M:%S'; }

# Only one watchdog at a time: a slow start can otherwise race itself and spawn
# two gateways on the same port, where the loser dies silently.
exec 9>"$LOCK"
if ! flock -n 9; then
    echo "$(stamp) skip: another watchdog holds the lock" >> "$LOG"
    exit 0
fi

if curl -sf -m 5 "http://127.0.0.1:${PORT}/api/health" >/dev/null 2>&1; then
    exit 0   # healthy: stay silent, do not spam the log every few minutes
fi

echo "$(stamp) health check failed, restarting gateway on port ${PORT}" >> "$LOG"

# Clear any half-dead process still squatting the port, otherwise the new one
# cannot bind and we would loop forever reporting "started" while serving nothing.
pkill -f "9router.*-p ${PORT}" >/dev/null 2>&1
sleep 2

nohup 9router -n -p "$PORT" --skip-update >/tmp/9router.out 2>&1 &
NEW_PID=$!
echo "$(stamp) started pid=$NEW_PID, waiting for readiness" >> "$LOG"

for _ in 1 2 3 4 5 6 7 8 9 10 11 12 13 14 15 16 17 18 19 20 21 22 23 24 25 26 27 28 29 30; do
    sleep 1
    if curl -sf -m 3 "http://127.0.0.1:${PORT}/api/health" >/dev/null 2>&1; then
        echo "$(stamp) gateway healthy again (pid=$NEW_PID)" >> "$LOG"
        exit 0
    fi
done

echo "$(stamp) ERROR: gateway did not become healthy within 30s" >> "$LOG"
exit 1
