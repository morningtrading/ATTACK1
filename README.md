# ATTACK1 — Live Copy-Trading Bot (VPS deployment)

Minimal, self-contained package that runs the **LIQUID_ATTACK live copy-trading bot** on a
VPS. It polls a curated set of Hyperliquid wallets, detects when they open/close perp
positions, and mirrors those trades on **your** account with risk management (stop-loss,
take-profit, trailing SL, position caps, an independent safety monitor).

This folder is extracted from the larger development repo and contains **only** the live
runtime — no dashboards, paper-trading engine, wallet-discovery tooling, docs, or historical
statistics. The bot creates its own state files on first run.

> ⚠️ **Real money.** `start_live_bot.sh` places real orders on Hyperliquid. Review
> `config_live.py` and your `.env` before starting.

---

## 1. What's inside

```
install.sh                 # one-shot VPS setup (venv + deps + checks)
start_live_bot.sh          # start the bot
stop_live_bot.sh           # stop the bot
requirements.txt           # pinned Python deps
.env.example               # credentials template (copy to .env)

run_live_bot.py            # entry point — main loop, portfolio printout
monitor_wallets_live.py    # polls the roster, detects BUY/SELL signals
live_trading_engine.py     # places/closes real orders, manages SL/TP
base_trading_engine.py     # shared engine logic, signal filters, sizing
hyperliquid_live.py        # Hyperliquid live order client (auth, fills)
hyperliquid_api.py
hyperliquid_api_async.py
config_live.py             # ALL tunables — read this before going live
config_paper_v3.py         # referenced by display code
safety_monitor.py          # independent thread: force-close on loss
market_regime.py           # market regime check (public Hyperliquid API)
display_utils.py csv_utils.py event_logger.py
bot_status_tracker.py filter_stats_tracker.py wallet_database_helpers.py

data/
  live_trading_wallets.json   # the wallet roster (see §4) — required input
  blocked_traders.json        # hard-blocked wallets — required input
```

State files written at runtime into `data/` (git-ignored, recreated if missing):
`live_trades.csv`, `live_positions.csv`, `live_portfolio.csv`, `live_wallet_signals.csv`,
`live_trader_performance.csv`, `bot_status.json`, `filter_stats.json`, `bot_events.csv`.

---

## 2. Setup on the VPS

```bash
# Extract
tar -xzf ATTACK1_*.tar.gz && cd ATTACK1

# Credentials — .env is NOT shipped; create it here
cp .env.example .env
nano .env        # set the two HYPER_LIQUID_* keys (see below)

# Install (creates ./.venv, installs pinned deps, verifies imports + .env)
./install.sh
```

`install.sh` is idempotent — safe to re-run. It does **not** start the bot.

### Required `.env` values
Only these two matter for live trading; the rest of `.env.example` is unused by this bot:

| Key | Meaning |
|-----|---------|
| `HYPER_LIQUID_ETH_PRIVATE_KEY` | API wallet private key used to **sign orders** |
| `HYPER_LIQUID_PUBLIC_ADDRESS`  | Your main account address where positions live |

`.env` is git-ignored and was deliberately excluded from the tarball — transfer the key over
a secure channel or paste it directly on the VPS.

---

## 3. Run

```bash
./start_live_bot.sh     # exports MOONDEV_LIVE_CONFIRMED=true, runs run_live_bot.py
./stop_live_bot.sh      # graceful stop (pkill), force-kills if needed
```

Keep it alive across SSH disconnects with **tmux**, **screen**, or a **systemd** unit:

```bash
tmux new -s attack1
./start_live_bot.sh
# detach: Ctrl-b then d   |   reattach: tmux attach -t attack1
```

Watch activity:
```bash
tail -f data/bot_events.csv          # event log
column -s, -t data/live_positions.csv | less -S   # open positions
```

---

## 4. The wallet roster (what gets mirrored)

`data/live_trading_wallets.json` (v2.0 format) holds **507 wallets**. The bot does **not**
trade all of them — at startup `load_active_wallets()` selects wallets whose `status` is
`active`, `premium`, or `probation` (today all 151 are plain `active`):

- **151 active** → polled and mirrored
- 280 disabled · 43 inactive · 33 blocked → carried in the file but never traded
- **13** active wallets are flagged `pure_mirror` (mirror exits 1:1 rather than using the
  bot's own TP/SL)

Each wallet carries a `margin_multiplier` (premium wallets reach ~3.5×). The bot also
computes a performance **tier** for each wallet *at runtime* from its trade history —
`Excellent` / `Good` / `Normal` / `under_obs`, or `Premium` for premium wallets — and that
tier scales the margin per copy (§5). Tier is derived, not stored in the JSON.

**To change which wallets are mirrored:** edit a wallet's `status` in this JSON (or replace
the whole file from your roster-maintenance workflow) and restart the bot. No code change
needed.

---

## 5. Risk configuration (`config_live.py`)

The bot currently ships in a conservative **BURN-IN** profile sized for a small (~$99)
account. Key knobs (all editable):

| Setting | Value | Meaning |
|---------|-------|---------|
| `LIVE_TRADING_ENABLED` | `True` | Must be True to place real orders |
| `MAX_LEVERAGE` | `2` | Hard leverage cap (burn-in; was 10) |
| `BASE_MARGIN_USD` | `6` | Base margin per copy, ×tier multiplier |
| `MAX_MARGIN_PER_COPY_USD` | `21` | Hard ceiling on margin per copied trade |
| `MAX_CONCURRENT_POSITIONS` | `8` | Worst-case ~$80 exposure on $99 |
| `MAX_POSITIONS_PER_WALLET` | `1` | One position per source wallet |
| `MIN_SIGNAL_VALUE_USD` | `1000` | Ignore source trades smaller than this (unleveraged) |
| `TAKE_PROFIT_PCT` / `STOP_LOSS_PCT` | `5` / `3` | TP / SL targets |
| `ENABLE_TRAILING_SL` | `True` | Trail after +1%, step 1.2% |
| `SAFETY_HARD_SL_PCT` | `6.0` | Safety monitor force-closes at 6% loss of margin |
| `MAX_DAILY_LOSS_PCT` | `90` | Pause for the day after this loss |
| `MIN_ACCOUNT_BALANCE` | `10` | Stop trading below $10 balance |
| `CHECK_INTERVAL_SECONDS` | `3` | Main loop poll cadence |
| `MIN_TIME_BETWEEN_TRADES` | `30` | Per-wallet cooldown (s) |

Filters that drop signals: blocked wallets/coins, market-regime, scalper filter
(`MIN_AVG_HOLD_TIME_MINUTES = 3`), consecutive-loss cutoff
(`STOP_IF_CONSECUTIVE_LOSSES = 4`). When you scale up the account, raise `MAX_LEVERAGE`,
`BASE_MARGIN_USD`, the per-copy cap, and `MAX_CONCURRENT_POSITIONS` together.

### Performance & debug tunables

These control caching and diagnostics (no effect on trade decisions unless noted):

| Setting | Default | Meaning |
|---------|---------|---------|
| `REALPNL_CACHE_SECONDS` | `120` | TTL for the cached Hyperliquid real-P&L export read (was re-read every tick) |
| `TRADES_CACHE_SECONDS` | `30` | TTL for the engine's trades-CSV read cache; invalidated immediately on each new trade |
| `REGIME_CACHE_SECONDS` | `300` | TTL for the market-regime check |
| `DEBUG_SIGNAL_FILTER` | `False` | When True, logs every signal's filter decision to `data/signal_filter_debug.log` (per-tick disk I/O — diagnostics only) |
| `BATCH_POSITION_PRICES` | `False` | When True, prices all open positions with one `allMids` call instead of one `get_ask_bid` per position. **Changes the price source for live TP/SL — verify in a supervised run before enabling.** |
| `DEFAULT_BOT_START_TIME` | `2025-01-01 00:00:00` | Fallback "since" timestamp for P&L display when `bot_status.json` is missing |

---

## 6. Safety & operations

- **Independent safety monitor** (`SAFETY_MONITOR_ENABLED = True`) runs on its own 30s
  thread and force-closes any position exceeding `SAFETY_HARD_SL_PCT` loss — a backstop in
  case the main SL order is missing.
- **SL verification** re-checks that every open position has a live SL order on the exchange
  every 5 minutes, retrying up to 3 times before closing the position.
- **Fresh state:** this deployment starts with no open-position history. It only manages
  positions it opens itself. If you have positions open from another instance, close/manage
  them there before cutting over.

---

## 7. Troubleshooting

| Symptom | Fix |
|---------|-----|
| `install.sh` import check errors | Re-run `./install.sh`; deps install before the check |
| Bot starts but never trades | Confirm `.env` keys are set; check `data/bot_events.csv` for filter rejects; ensure active wallets exist in the roster |
| "balance below minimum" | Account under `MIN_ACCOUNT_BALANCE` ($10) — fund it |
| Orders rejected as too small | Source trade under `MIN_ORDER_NOTIONAL_USD` ($10) — expected, skipped |
| Want it to survive reboot | Wrap `start_live_bot.sh` in a systemd unit |

Version: tracked in git (branch / commit on `morningtrading/ATTACK1`). Built from the
LIQUID_ATTACK live path. There is no separate `VERSION` file in this deployment.
