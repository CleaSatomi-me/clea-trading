#!/usr/bin/env bash
# Refresh mark prices for open positions. Runs every few minutes so the public
# dashboard's "Harga" and "R berjalan" columns track the exchange between ticks.
set -euo pipefail
/usr/bin/python3 "$HOME/.hermes/scripts/prices.py"
