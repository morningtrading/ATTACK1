# ATTACK1 — Live Copy-Trading Bot (VPS deployment)

Minimal, self-contained package to run the LIQUID_ATTACK live copy-trading bot on a VPS.
Mirrors trades from a curated roster of Hyperliquid wallets with risk management.

This folder contains **only** what the live bot needs — no dashboards, paper engine,
wallet-discovery tooling, docs, or historical statistics. The bot creates its own state
files (`data/live_*.csv`, `bot_status.json`, etc.) on first run.

## Contents

```
run_live_bot.py            # entry point
monitor_wallets_live.py    # polls the roster, detects open/close signals
live_trading_engine.py     # places real orders
base_trading_engine.py     # shared engine logic / filters
hyperliquid_live.py        # Hyperliquid live order client
hyperliquid_api.py / _async.py
config_live.py             # all tunables (position size, limits, filters)
config_paper_v3.py         # referenced by display code
safety_monitor.py          # force-close on loss / circuit breakers
market_regime.py           # regime check via public Hyperliquid API
display_utils.py csv_utils.py event_logger.py
bot_status_tracker.py filter_stats_tracker.py wallet_database_helpers.py
start_live_bot.sh / stop_live_bot.sh
data/
  live_trading_wallets.json   # the wallet roster (507 wallets) — required input
  blocked_traders.json        # blocked wallets — required input
```

## Setup on the VPS

```bash
# 1. Python venv (start_live_bot.sh expects ./.venv/bin/python3)
python3 -m venv .venv
./.venv/bin/pip install -r requirements.txt

# 2. Credentials — copy the template and fill in your keys
cp .env.example .env
nano .env     # set HYPER_LIQUID_ETH_PRIVATE_KEY and HYPER_LIQUID_PUBLIC_ADDRESS
```

`.env` is git-ignored — keep your private key off any remote.

## Run

```bash
./start_live_bot.sh    # starts run_live_bot.py (auto-confirms live mode)
./stop_live_bot.sh     # gracefully stops it
```

To keep it alive across SSH disconnects, run under `tmux`, `screen`, or a `systemd` unit.

## Configuration

All trading parameters (position size, daily loss limit, min balance, filters, poll
interval) live in `config_live.py`. Review before going live.

## Notes

- **Fresh state:** this deployment starts with no open-position history. It will only
  manage positions it opens itself. If you have positions open elsewhere, close/manage
  them with the original instance before cutting over.
- **Roster refresh:** `data/live_trading_wallets.json` is a point-in-time snapshot.
  Replace it from your roster-maintenance workflow to update which wallets are copied.
- **Real money:** `start_live_bot.sh` places real orders on Hyperliquid. Verify `.env`
  and `config_live.py` first.
