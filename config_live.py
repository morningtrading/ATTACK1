#!/usr/bin/env python3
"""
🌙 Moon Dev's Live Trading Configuration
⚠️ LIVE TRADING - REAL MONEY AT RISK ⚠️

Configuration for live copy trading on Hyperliquid
More conservative settings than paper trading
"""

from pathlib import Path
import json

# ==================== DIRECTORIES ====================
BASE_DIR = Path(__file__).parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(exist_ok=True)

# ==================== LIVE OUTPUT FILES ====================
WALLETS_DB_FILE = DATA_DIR / "live_wallets_database.csv"
TRADES_LOG_FILE = DATA_DIR / "live_wallet_trades_log.csv"
PERFORMANCE_FILE = DATA_DIR / "live_trader_performance.csv"

# Live trading specific files
LIVE_WALLETS_FILE = DATA_DIR / "live_trading_wallets.json"
LIVE_TRADES_FILE = DATA_DIR / "live_trades.csv"
LIVE_POSITIONS_FILE = DATA_DIR / "live_positions.csv"
LIVE_PORTFOLIO_FILE = DATA_DIR / "live_portfolio.csv"

# Hyperliquid trade history sync
HYPERLIQUID_HISTORY_FILE = DATA_DIR / "real_hyperliquid_trades.csv"
HYPERLIQUID_SYNC_INTERVAL = 120  # Sync every 2 minutes (in seconds)
HYPERLIQUID_HISTORY_DAYS = 1  # Keep last N days of history

# ==================== BLOCKED TRADERS ====================
# Wallet addresses to completely skip (0% loss on these traders)
# All blocked traders are now loaded from data/blocked_traders.json
# Use add_banned_trader.py to add new ones

BLOCKED_TRADERS = set()

# Load blocked traders from blocked_traders.json
BLOCKED_TRADERS_FILE = DATA_DIR / "blocked_traders.json"
if BLOCKED_TRADERS_FILE.exists():
    try:
        with open(BLOCKED_TRADERS_FILE, 'r') as f:
            blocked_data = json.load(f)
            if 'blocked_wallets' in blocked_data:
                BLOCKED_TRADERS.update(blocked_data['blocked_wallets'])
    except Exception as e:
        print(f"⚠️  Warning: Could not load blocked_traders.json: {e}")

# ==================== BLOCKED COINS ====================
# Coins with historically poor performance - block all trades on these
# Based on analysis from analyze_trader_performance.py
# Updated: 2025-11-18
BLOCKED_COINS = {
    'XRP',      # 0% WR over 30 trades
    'WIF',      # Heavy losses ($-21.24) + 0% WR - 4 trades
    'MELANIA',  # Heavy losses ($-29.95) + 0% WR - 3 trades
    'PAXG',     # 0% WR over 5 trades
    'IOTA',     # High volume (22 trades) + terrible WR (9.1%)
    'HYPE',     # Re-blocked 2026-06-04 — 70% of realized losses (loss-Pareto); was unblocked earlier same day
}

# Minimum win rate percentage (same as paper)
MIN_WIN_RATE = 50.0

# Maximum drawdown percentage (lower than paper)
MAX_DRAWDOWN = 50.0  # 30% vs 50% paper

# Minimum total trades (more history required)
MIN_TOTAL_TRADES = 10  # 20 vs 10 paper

# ==================== LIVE TRADING MASTER SWITCH ====================
LIVE_TRADING_ENABLED = True  # ⚠️ MUST BE TRUE TO TRADE REAL MONEY

# ==================== ACCOUNT PROTECTION ====================
# BURN-IN (2026-05-31): first live test on a ~$99 account. NOTE: these are
# deliberately loose per operator request — the account-level safety net is
# effectively off; per-trade SL + the $21 margin cap are the real guardrails.
MIN_ACCOUNT_BALANCE = 10.0        # Stop trading only if balance drops below $10 (near-total drawdown allowed)
MAX_DAILY_LOSS_PCT = 50.0          # Operator: pause after 50% daily loss (was 90%)
MAX_DAILY_LOSS_USD = 89.0          # Reference value (actual limit calculated from real balance at startup)
# UPDATED 2025-11-10: Daily loss limit now calculated dynamically from account balance at bot start

# ==================== SIGNAL QUALITY FILTERS ====================
# Filter out low-conviction signals from tracked traders
# Pass if position_value (unleveraged) >= MIN_SIGNAL_VALUE_USD

# Position value filter ONLY (skin/margin filters disabled)
MIN_SIGNAL_VALUE_USD = 1000.0      # Minimum unleveraged position value in USD

# Legacy margin filter (disabled)
# MIN_SIGNAL_MARGIN_PCT = 0.0      # Unused

# Signal passes if: value >= $1000
# Example 1: $3000 position → ✅ PASS
# Example 2: $900 position  → ❌ FAIL

# ==================== POSITION SIZING (DYNAMIC MARGIN) ====================
# margin per copy = BASE_MARGIN_USD × tier_multiplier (same system as paper)
BASE_MARGIN_USD = 6                 # BURN-IN: 6 × 3.5 (top premium) = $21, so the cap below binds exactly
MAX_MARGIN_PER_COPY_USD = 21.0      # BURN-IN: HARD ceiling per copy regardless of multiplier (premium wallets reach 3.5×)
MIN_ORDER_NOTIONAL_USD = 10.0       # BURN-IN: skip copies under Hyperliquid's ~$10 min notional before hitting the exchange
RECENT_TRADES_WINDOW = 10              # Last N trades to analyze
MIN_TRADES_FOR_SCALING = 1             # Aligned to paper (was 5). Score-based
                                       # bucketing kicks in after the first close;
                                       # the loss-rate guard at
                                       # base_trading_engine.py:307 still demotes
                                       # any wallet with >50% recent loss rate.

# Margin multipliers based on performance score (0-100) - More conservative
MARGIN_MULTIPLIER_EXCELLENT = 2.0      # Score >= 85 (vs 3.0x paper)
MARGIN_MULTIPLIER_GOOD = 1.5           # Score >= 65 (vs 2.0x paper)
MARGIN_MULTIPLIER_NORMAL = 0.5         # Score >= 45 (REDUCED from 1.0x)
MARGIN_MULTIPLIER_POOR = 0.25          # Score < 45 (REDUCED from 0.5x)

# Performance score thresholds (higher bar than paper)
SCORE_THRESHOLD_EXCELLENT = 85         # vs 80 paper
SCORE_THRESHOLD_GOOD = 65              # vs 60 paper
SCORE_THRESHOLD_NORMAL = 45            # vs 40 paper

# ==================== RISK MANAGEMENT ====================
# More conservative than paper
TAKE_PROFIT_PCT = 5                # Tighter TP (vs 3% paper)
STOP_LOSS_PCT = 3                    # Tighter SL (vs 2% paper)

# Trailing stop loss settings
ENABLE_TRAILING_SL = True
TRAILING_SL_TRIGGER_PCT = 1          # Start trailing sooner (vs 0.5% paper)
TRAILING_SL_STEP_PCT = 1.2             # Lock in profits faster (vs 0.6% paper)

# Advanced filtering - stop copying underperforming traders
# Block wallet if BOTH conditions are true:
# 1. Has N consecutive losses (STOP_IF_CONSECUTIVE_LOSSES)
# 2. Total losing trades > total winning trades
ENABLE_TRADER_FILTERING = True
STOP_IF_CONSECUTIVE_LOSSES = 4  # Increased from 3 to avoid premature blocking

# ==================== SCALPER FILTERING ====================
# Skip traders who close positions too quickly (high-frequency scalpers)
# Scalpers typically hold for 1-5 minutes and take 0.01-0.1% profits
# These tiny moves don't cover fees/slippage, resulting in net losses
ENABLE_SCALPER_FILTERING = True
MIN_AVG_HOLD_TIME_MINUTES = 3   # Skip traders with average hold time < 3 minutes
MIN_TRADES_FOR_HOLD_TIME_CHECK = 3  # Need at least 3 trades to calculate avg hold time

# ==================== TRADE DIRECTION MODE ====================
# Filter which signal directions the bot should execute
# Options: "BOTH" (default), "LONG_ONLY", "SHORT_ONLY"
TRADE_MODE = "BOTH"

# Maximum leverage to use (safety cap) - More conservative
# NOTE: Actual leverage will be capped to coin's maxLeverage if lower (e.g., 3x for IOTA/SUPER/MEME)
MAX_LEVERAGE = 5  # Operator: raised to 5x (was 2x burn-in); cross-source cap still 2

# Tighter cap applied when the source wallet's position is in CROSS margin mode.
# We trade ISOLATED, so the source can survive deeper drawdowns than we can.
# Halving leverage roughly doubles our survival distance and brings our
# liquidation point closer to where CROSS-source wallets actually exit losers.
# Signals with unknown margin_type fall back to this conservative cap.
MAX_LEVERAGE_CROSS_SOURCE = 2  # BURN-IN: must be ≤ MAX_LEVERAGE (validator enforces); was 5

# ==================== MONITORING SETTINGS ====================
# How often to check for new trades (seconds)
# UPDATED 2026-06-04: Raised 3s->30s to stop the 429 storm. With ~500 wallets
# the per-wallet clearinghouseState poll alone is ~15x Hyperliquid's info
# budget at 3s; the rate limiter below is the real binding constraint, this
# just stops the loop from re-firing before a sweep finishes.
CHECK_INTERVAL_SECONDS = 30

# ─── Wallet-poll API rate limit ──────────────────────────────────────────
# Objective: keep the async wallet poller under Hyperliquid's /info budget
#   (~1200 weight/min/IP; clearinghouseState = weight 2 => ~600 calls/min =
#   10/s sustainable). We cap at 8/s to leave headroom for the engine's own
#   position/account calls that share the same IP budget.
# Rationale: the async client defaulted to 50 calls/s (~5x the real budget),
#   so it fired far past what the server accepts and ate 429s.
# Effect: a full sweep of N wallets takes ~N/8 seconds (paced, not rejected).
API_RATE_LIMIT_CALLS = 8          # max API calls per period (per poller instance)
API_RATE_LIMIT_PERIOD = 1.0       # seconds

# Maximum concurrent open positions (more conservative)
MAX_CONCURRENT_POSITIONS = 8  # BURN-IN: 8 × $10 max margin = $80 worst-case, buffer on $99 (was 20)

# Maximum positions per wallet (limits risk per trader)
MAX_POSITIONS_PER_WALLET = 1  # BURN-IN: 1 per wallet for max diversification on small account (was 2)

# Maximum positions per coin per wallet (avoid doubling down)
# UPDATED 2025-11-10: Changed from 2 to 1 for strict enforcement (1 trade per coin per wallet)
MAX_POSITIONS_PER_COIN_PER_WALLET = 1

# ==================== SAFETY MONITOR (CRITICAL) ====================
# Independent thread that continuously monitors positions and force-closes
# any that breach hard stop loss limits. This runs separately from main bot.
SAFETY_MONITOR_ENABLED = True          # Enable independent safety monitor thread
SAFETY_MONITOR_INTERVAL = 30           # Check positions every N seconds
SAFETY_HARD_SL_PCT = 6.0               # Force-close at this % loss OF MARGIN (safety_monitor uses unrealized_pnl/margin).
                                       # At 2x leverage, 6% margin = 3% price — aligns with the 3% exchange/software SL.
                                       # Was 1.5% margin (≈0.75% price at 2x), which pre-empted the intended 3% stop.

# Stop Loss Verification Settings
VERIFY_SL_ORDERS = True                # Verify SL orders are placed on exchange
SL_VERIFICATION_INTERVAL = 300         # Health check SL orders every 5 minutes
SL_PLACEMENT_MAX_RETRIES = 3           # Retry SL placement N times before closing

# ==================== TRADE EXECUTION ====================
# Minimum time between trades from same wallet on same coin (seconds)
# Prevents rapid-fire scalping from accumulating margin on one coin
# Example: If wallet flips SOL LONG→SHORT→LONG every 5 seconds, only first trade executes
MIN_TIME_BETWEEN_TRADES = 30  # Recommended: 30-60 seconds

# ==================== PERFORMANCE / CACHING ====================
# Objective: stop re-reading large CSVs / exports from disk on every poll tick.
# Rationale: the main loop runs every CHECK_INTERVAL_SECONDS (3s); globbing the
# Downloads dir + reading the Hyperliquid export and the trades CSV on every tick
# is wasteful disk I/O. These TTLs let hot paths serve cached data and refresh
# only periodically. Dependencies: read by display_utils / the trading engine.
# Expected output: identical values, just refreshed at most once per TTL window.
# How to test: set a short TTL and confirm the cache-refresh cadence in logs.
REALPNL_CACHE_SECONDS = 120     # TTL for get_hyperliquid_real_pnl() disk read+glob
TRADES_CACHE_SECONDS = 30       # TTL for the engine's trades-CSV DataFrame cache
REGIME_CACHE_SECONDS = 300      # TTL for market-regime detection (was a getattr default)

# Debug toggle: when True, the signal table writes one line per rendered signal to
# data/signal_filter_debug.log. Default OFF — that write is per-tick disk I/O.
# Turn on only while diagnosing why signals are/aren't passing the filters.
DEBUG_SIGNAL_FILTER = False

# Fallback "bot start time" used by display code when data/bot_status.json is
# absent. Far-past sentinel so "P&L since start" includes all history rather than
# silently dropping trades. Was hardcoded inside display_utils.
DEFAULT_BOT_START_TIME = "2025-01-01 00:00:00"

# Batch the per-position price fetch in update_positions via a single allMids call
# instead of one get_ask_bid() per open position. DEFAULT OFF: this changes the
# price source that drives LIVE TP/SL trigger decisions, so verify it in a
# supervised live run (compare mids vs get_ask_bid midpoints) before enabling.
# When True, any coin missing from the allMids response falls back to get_ask_bid.
BATCH_POSITION_PRICES = False

# ==================== HYPERLIQUID SETTINGS ====================
# Will read from local .env file
ENV_FILE = BASE_DIR / ".env"

# ==================== TELEGRAM NOTIFICATIONS ====================
# Objective: push a Telegram message on every trade open/close so the operator
#   can follow the headless bot from their phone.
# Rationale: cheapest "is it alive / what did it just do" signal; one HTTPS POST.
# Credentials live in .env (NEVER commit them) and are loaded here:
#   TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID
# Setup: @BotFather -> /newbot -> token; message the bot once; then
#   https://api.telegram.org/bot<TOKEN>/getUpdates -> read chat.id
# Test: python LIQ_telegram_notifier.py
import os
from dotenv import load_dotenv
load_dotenv(ENV_FILE)

TELEGRAM_ENABLED = True              # master switch for all Telegram messages
# Accept several key spellings so existing .env files work unchanged:
#   token:   TELEGRAM_BOT_TOKEN | TELEGRAM_TOKEN | telegram_token
#   chat id: TELEGRAM_CHAT_ID   | telegram_id
TELEGRAM_BOT_TOKEN = (
    os.getenv("TELEGRAM_BOT_TOKEN")
    or os.getenv("TELEGRAM_TOKEN")
    or os.getenv("telegram_token")
    or ""
).strip()
TELEGRAM_CHAT_ID = (
    os.getenv("TELEGRAM_CHAT_ID")
    or os.getenv("telegram_id")
    or ""
).strip()
TELEGRAM_NOTIFY_OPEN = True          # message when a position opens
TELEGRAM_NOTIFY_CLOSE = True         # message when a position closes (with PnL)
TELEGRAM_TIMEOUT_SEC = 10            # per-request HTTP timeout

# Import and use display function
from display_utils import print_live_mode_warning

# ==================== CONFIG VALIDATION ====================
def validate_config():
    """Validate configuration values at startup to catch errors early"""
    errors = []
    warnings = []
    
    # Validate leverage
    if MAX_LEVERAGE <= 0 or MAX_LEVERAGE > 50:
        errors.append(f"MAX_LEVERAGE must be 1-50, got {MAX_LEVERAGE}")
    if MAX_LEVERAGE_CROSS_SOURCE <= 0 or MAX_LEVERAGE_CROSS_SOURCE > MAX_LEVERAGE:
        errors.append(
            f"MAX_LEVERAGE_CROSS_SOURCE must be 1..MAX_LEVERAGE ({MAX_LEVERAGE}), "
            f"got {MAX_LEVERAGE_CROSS_SOURCE}"
        )
    
    # Validate percentages
    if TAKE_PROFIT_PCT <= 0:
        errors.append(f"TAKE_PROFIT_PCT must be positive, got {TAKE_PROFIT_PCT}")
    if STOP_LOSS_PCT <= 0:
        errors.append(f"STOP_LOSS_PCT must be positive, got {STOP_LOSS_PCT}")
    if STOP_LOSS_PCT > TAKE_PROFIT_PCT * 3:
        warnings.append(f"SL ({STOP_LOSS_PCT}%) > 3x TP ({TAKE_PROFIT_PCT}%) - risky ratio")
    
    # Validate margin
    if BASE_MARGIN_USD <= 0:
        errors.append(f"BASE_MARGIN_USD must be positive, got {BASE_MARGIN_USD}")
    if MARGIN_MULTIPLIER_POOR <= 0 or MARGIN_MULTIPLIER_EXCELLENT <= 0:
        errors.append(f"Margin multipliers must be positive")
    if MARGIN_MULTIPLIER_POOR > MARGIN_MULTIPLIER_EXCELLENT:
        errors.append(f"MARGIN_MULTIPLIER_POOR ({MARGIN_MULTIPLIER_POOR}) > EXCELLENT ({MARGIN_MULTIPLIER_EXCELLENT})")
    
    # Validate account limits
    if MIN_ACCOUNT_BALANCE <= 0:
        errors.append(f"MIN_ACCOUNT_BALANCE must be positive, got {MIN_ACCOUNT_BALANCE}")
    if MAX_DAILY_LOSS_PCT <= 0 or MAX_DAILY_LOSS_PCT > 100:
        errors.append(f"MAX_DAILY_LOSS_PCT must be 0-100, got {MAX_DAILY_LOSS_PCT}")
    
    # Validate position limits
    if MAX_CONCURRENT_POSITIONS <= 0:
        errors.append(f"MAX_CONCURRENT_POSITIONS must be positive, got {MAX_CONCURRENT_POSITIONS}")
    
    # Print results
    if errors:
        print("\n" + "=" * 70)
        print("❌ CONFIG VALIDATION ERRORS:")
        for err in errors:
            print(f"  ❌ {err}")
        print("=" * 70)
        raise ValueError("Invalid configuration - fix errors above")
    
    if warnings:
        print("\n" + "=" * 70)
        print("⚠️  CONFIG WARNINGS:")
        for warn in warnings:
            print(f"  ⚠️  {warn}")
        print("=" * 70)
    
    return True

# ==================== SAFETY WARNINGS ====================
if LIVE_TRADING_ENABLED:
    # Validate config before showing warnings
    validate_config()
    
    print_live_mode_warning(
        base_margin=BASE_MARGIN_USD,
        max_positions=MAX_CONCURRENT_POSITIONS,
        max_leverage=MAX_LEVERAGE,
        take_profit_pct=TAKE_PROFIT_PCT,
        stop_loss_pct=STOP_LOSS_PCT,
        daily_loss_limit=MAX_DAILY_LOSS_USD
    )
