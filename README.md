# clea-trading

Signal scanner and paper-trading harness for BingX perpetuals.

**Status: UNPROVEN.** The signals this repo produces are an experiment under
evaluation, not trade recommendations. The level-selection research layer was
closed as FAILED on 2026-12-06 (see `data/`). Nothing here has demonstrated a
trading edge.

## What runs

| Script | Role | Cadence |
|---|---|---|
| `scripts/hourly_signal_scan_v2.py` | Reads CoinGecko top-250 + BingX contracts, builds 1H setups, publishes `signals_latest.json` | hourly |
| `scripts/paper_trade.py` | Ledger engine: opens positions from the feed, applies slippage, settles against klines | library |
| `scripts/paper_tick.py` | Hourly settle/open tick; also refreshes the xlsx and the dashboard | hourly |
| `scripts/dashboard.py` | Renders a self-contained HTML dashboard from the ledger | on tick |
| `scripts/export_xlsx.py` | Exports the ledger to a formatted workbook | on tick |

One scan, two consumers: the chat report and the paper ledger read the SAME
published JSON, so the scoreboard can never measure a different strategy than
the one published.

## Design decisions worth knowing

- **Single timeframe for geometry.** Earlier versions mixed 15m ATR with 1H
  pivots, which put stop width at a median of 65 ATR against a 2.0 cap and
  rejected 158/158 candidates. All geometry is now 1H.
- **Stop measured from the far edge of the entry zone.** The zone is built
  *around* the level, so a stop at `level + buffer` lands inside the zone.
  Measured: buffer from level 0.06 ATR vs zone half-width 0.20 ATR.
- **A display label is not a contract.** 780 of 922 live BingX contracts have
  `displayName != symbol` (TRUMP → TRUMPSOL, GRAM → GRAMTON). Klines are
  fetched with the contract symbol; the feed carries `api_sym` alongside the
  display `sym`. Two labels are shared by two live contracts (MASK, ONE) and
  are refused as ambiguous rather than resolved arbitrarily.
- **Worse fill = worse price, not smaller risk.** Slippage is applied to the
  entry price; computing `risk = stop - (entry + slip)` silently shrinks the
  stop and inflates every R.
- **One batch per published scan.** Without a `last_feed` guard, a second tick
  opens the NEXT N signals from the same hour, doubling exposure.
- **Every report carries a rejection census.** A silent empty report is a
  broken scanner, not "no setups".

## Known-open problems

Measured on the first 24 closed trades (2026-12-06):

- Entry zones sit in **thin volume**, not at volume nodes: median ratio
  `share/base = 0.43x`. `volume_zones()` is used only to nudge the stop, never
  to place the entry.
- **Targets are beyond the available move**: MFE median 0.48R while TP1 sits at
  1.92R; only 8/24 trades ever reached 1.9R.
- Stops are **not too tight**: of 23 trades that hit SL, only 4 (17%) reversed
  ≥1R afterwards.
- Average win (+1.09R) is **smaller** than average loss (−1.15R) at 29% winrate.

## Not in this repo

Ledger state, trade history, credentials, and live account data. Those stay
local. `.env` and `*.json` state files are git-ignored.

## Setup

```bash
export PATH="$HOME/.local/bin:$PATH"   # gh CLI
python3 scripts/hourly_signal_scan_v2.py    # needs network; writes signals_latest.json
python3 scripts/paper_tick.py               # settles and opens from the feed
```

`export_xlsx.py` and `dashboard.py` need `openpyxl`; on this box that means
`/usr/bin/python3`, not the venv interpreter.
