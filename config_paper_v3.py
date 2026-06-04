#!/usr/bin/env python3
"""
🌙 Moon Dev's Paper Trading Configuration V3
✅ PAPER TRADING - NO REAL MONEY AT RISK ✅

VERSION 3 - Optimized based on 8-hour analysis (2025-11-29)
Key changes:
- Block FARTCOIN (caused 97% of losses)
- Tighter SL: 0.6% (was 1.2%) to prevent slippage disasters
- Lower TP: 2.0% (was 3.5%) to capture more wins
- Reduced base margin: $30 (was $40) to limit tail loss damage
- Blocked underperforming wallets from 8h analysis
"""

from pathlib import Path
import json

# ==================== DIRECTORIES ====================
BASE_DIR = Path(__file__).parent
DATA_DIR = BASE_DIR / "data"
DATA_DIR.mkdir(exist_ok=True)

# ==================== PAPER TRADING FILES ====================
# V3-specific output files to avoid mixing with v1/v2 results
PAPER_POSITIONS_FILE = DATA_DIR / "paper_v3_positions.csv"
PAPER_TRADES_FILE = DATA_DIR / "paper_v3_trades.csv"
PAPER_PORTFOLIO_FILE = DATA_DIR / "paper_v3_portfolio.csv"
PERFORMANCE_FILE = DATA_DIR / "paper_v3_trader_performance.csv"

# ==================== SHARED FILES (Read-Only) ====================
# These files are shared with live bot - paper bot only reads them
LIVE_WALLETS_FILE = DATA_DIR / "live_trading_wallets.json"
BLOCKED_TRADERS_FILE = DATA_DIR / "blocked_traders.json"

# ==================== PAPER TRADING SETTINGS ====================
LIVE_TRADING_ENABLED = False  # ✅ MUST BE FALSE FOR PAPER TRADING

# Starting balance for paper trading
INITIAL_BALANCE = 1000.0  # Paper starting balance

# ==================== BLOCKED TRADERS ====================
# Wallet addresses to completely skip
# V3: Added underperforming wallets from 8h analysis

BLOCKED_TRADERS = set()
# Cleared 2026-05-09 -- old Nov 2025 data was stale
# Bot DB (live_trading_wallets.json status=blocked) handles blocking now

# Load additional blocked traders from JSON file
if BLOCKED_TRADERS_FILE.exists():
    try:
        with open(BLOCKED_TRADERS_FILE, 'r') as f:
            blocked_data = json.load(f)
            if 'blocked_wallets' in blocked_data:
                BLOCKED_TRADERS.update(blocked_data['blocked_wallets'])
    except Exception as e:
        print(f"⚠️  Warning: Could not load blocked_traders.json: {e}")

# ==================== BLOCKED WALLET FILTER (PAPER ONLY) ====================
# V3: Enable wallet blocking to filter out underperformers
ENABLE_BLOCKED_WALLET_FILTER = True

# ==================== BLOCKED COINS ====================
# V3: Added FARTCOIN - caused -$10.21 loss (97% of 8h losses)
BLOCKED_COINS = {
    # Original blocks
    'XRP',      # 0% WR over 30 trades
    'WIF',      # Heavy losses
    'MELANIA',  # Heavy losses
    'PAXG',     # 0% WR
    'IOTA',     # Terrible WR
    
    # V3 additions from 8-hour analysis
    'FARTCOIN', # -$10.21 in 8h, avg -$2.55 per trade, 50% of trades hit SL with -$2.29 avg
}

# ==================== BLOCKED COIN+DIRECTION COMBOS ====================
# Block specific coin+direction pairs (surgical filtering)
# Based on 69-trade analysis May 2026
BLOCKED_COIN_DIRECTIONS = {
    ('ETH', 'SHORT'),     # 33% WR, -$11.49 — biggest single drain
    ('BTC', 'LONG'),      # 25% WR, -$8.99
    ('TON', 'LONG'),      #  0% WR, -$5.21
    ('SAGA', 'SHORT'),    # 33% WR, -$3.76
    ('BNB', 'SHORT'),     #  0% WR, -$4.12
    # Added 2026-05-23 from 5-day analysis: HYPE LONG is the best signal
    # (86% WR / +$166), HYPE SHORT is the worst (48% WR / -$172, six of
    # seven -15% emergency-SL blowups in last 5d were HYPE SHORTs).
    ('HYPE', 'SHORT'),
}

# ==================== ACCOUNT PROTECTION ====================
MIN_ACCOUNT_BALANCE = 50.0         # Stop if balance drops below $50
MAX_DAILY_LOSS_PCT = 50.0          # Pause if daily loss exceeds 50%
MAX_DAILY_LOSS_USD = 500.0         # 50% of starting balance

# ==================== SIGNAL QUALITY FILTERS ====================
# Paper uses ONLY a position value filter; skin/margin filters disabled
MIN_SIGNAL_VALUE_USD = 200.0
# MIN_SKIN_IN_GAME_PCT = 0.0   # Unused
# MIN_SIGNAL_MARGIN_PCT = 0.0  # Unused

# ==================== POSITION SIZING (DYNAMIC MARGIN) ====================
# margin per copy = BASE_MARGIN_USD × tier_multiplier (see thresholds below)
# V3: Reduced base margin from $40 to $30 to limit tail loss damage
BASE_MARGIN_USD = 30
RECENT_TRADES_WINDOW = 2
MIN_TRADES_FOR_SCALING = 1

# Margin multipliers - match live bot (more conservative)
MARGIN_MULTIPLIER_EXCELLENT = 2.0      # Score >= 85 → $60 margin (was $80)
MARGIN_MULTIPLIER_GOOD = 1.5           # Score >= 65 → $45 margin (was $60)
MARGIN_MULTIPLIER_NORMAL = 0.5         # Score >= 45 → $15 margin (was $20)
MARGIN_MULTIPLIER_POOR = 0.25          # Score < 45 → $7.50 margin (was $10)

# Performance score thresholds
SCORE_THRESHOLD_EXCELLENT = 85
SCORE_THRESHOLD_GOOD = 65
SCORE_THRESHOLD_NORMAL = 45

# ==================== RISK MANAGEMENT ====================
# V3: Tighter SL to prevent slippage disasters, lower TP to capture more wins
TAKE_PROFIT_PCT = 3.0              # raised from 2.0 -- better risk/reward
STOP_LOSS_PCT = 1.5                # raised from 0.6 -- was too tight, causing premature stops

# Time-based exits (optimized via Pareto analysis May 2026)
MAX_TRADE_DURATION_HOURS = 24       # Hard exit for losers (25% WR after 24h)
TIME_STOP_BREAKEVEN_HOURS = 12     # Move SL to BE/Aggressive after 12h (momentum decay starts)

# Trailing stop loss settings
ENABLE_TRAILING_SL = True
TRAILING_SL_TRIGGER_PCT = 1.0      # Match live bot (was 0.5)
TRAILING_SL_STEP_PCT = 1.2         # Match live bot (was 0.3)

# ==================== HARD SL (SAFETY CUTOFF) ====================
SAFETY_HARD_SL_PCT = 1.0           # Hard SL at 1.0% (was 1.5%) — catches losers faster

# ==================== PURE-MIRROR MODE ====================
# Wallets flagged pure_mirror=true in live_trading_wallets.json bypass TP /
# soft-SL / trailing-SL entirely and only exit when the source wallet exits.
# A single catastrophic safety stop fires at this raw-price-move threshold.
#
# Selected per WALLETHUNTING backtest 8f2ac99 (drawdown analysis):
#   mirror_sl10:  +149.87% return / -52.78% max DD  → risk-adj 2.8
#   mirror_sl15:  +207.45% return / -30.67% max DD  → risk-adj 6.7  ★
#   follow_only:  +208.16% return / -29.95% max DD  → risk-adj 6.9
# At -10% the stop fires on trades that would have recovered, concentrating
# losses at the worst moment. At -15% it fires only once in 369 trades —
# near-pure follow_only with insurance against true catastrophe. ~2.3× the
# risk-adjusted return of -10%.
MIRROR_EMERGENCY_CLOSE_PCT = -15.0

# Pure-mirror time cap for SHORT positions only.
# Background: in pure_mirror mode the engine skips TP/SL/trailing AND the
# MAX_TRADE_DURATION_HOURS check, so positions can only exit on a wallet
# close or the -15% emergency stop. 5-day analysis (2026-05-23) showed
# 6/7 emergency-SL blowups were HYPE SHORTs aged 17–56h. Longs are
# working (HYPE LONG: 86% WR / +$166) so this cap is short-side only.
# Set to 0 to disable.
MIRROR_SHORT_MAX_DURATION_HOURS = 18

# Defensive global override: when True, every new position is forced into
# pure-mirror mode regardless of the wallet's pure_mirror flag in
# live_trading_wallets.json. Use this as a belt-and-suspenders for the
# current "all WALLETHUNTING, no TP/SL" setup, so a misconfigured wallet
# entry can't accidentally re-enable TP/SL/trailing.
FORCE_PURE_MIRROR = True

# Advanced filtering
ENABLE_TRADER_FILTERING = True
STOP_IF_CONSECUTIVE_LOSSES = 2     # Optimized: block bad wallets faster (was 4)

# ==================== SCALPER FILTERING ====================
ENABLE_SCALPER_FILTERING = True
MIN_AVG_HOLD_TIME_MINUTES = 3
MIN_TRADES_FOR_HOLD_TIME_CHECK = 3

# ==================== TRADE DIRECTION MODE ====================
# V3: Keep BOTH - 8h analysis shows LONGs performing better recently
TRADE_MODE = "BOTH"  # "BOTH", "LONG_ONLY", or "SHORT_ONLY"

# ==================== MARKET REGIME FILTER ====================
# Normal: align with BTC trend (bullish→LONG only, bearish→SHORT only).
# Reverse: counter-trend (bullish→SHORT only, bearish→LONG only) — matches
# the observed wallet behavior (README finding: 60% WR shorts in bull,
# 53% WR longs in bear). Only one of these should be True at a time.
ENABLE_MARKET_REGIME_FILTER = False
ENABLE_REVERSE_REGIME_FILTER = True
REGIME_CACHE_SECONDS = 300       # Re-detect BTC regime at most every 5min

# ==================== LEVERAGE SETTINGS ====================
MAX_LEVERAGE = 10                   # Can test higher leverage (live uses 10)
# Tighter cap for CROSS-source positions; see config_live.py for rationale.
# Signals with unknown margin_type also fall back to this conservative cap.
MAX_LEVERAGE_CROSS_SOURCE = 5

# ==================== MONITORING SETTINGS ====================
# Wired into run_paper_bot_v3.py poll loop. Real cycle takes ~1.4s avg / 3s max
# (measured 2026-05-14, 200 cycles). 5s = ~70% margin over p99, ~3x faster than
# the old hardcoded 15s. HL rate-limit headroom: 34 wallets / 5s = 6.8 calls/s
# vs ~20/s quota.
CHECK_INTERVAL_SECONDS = 5

# Maximum concurrent open positions
MAX_CONCURRENT_POSITIONS = 20

# Maximum positions per wallet
MAX_POSITIONS_PER_WALLET = 2       # Same as live (was 3)

# Maximum positions per coin per wallet
MAX_POSITIONS_PER_COIN_PER_WALLET = 1

# ==================== TRADE EXECUTION ====================
MIN_TIME_BETWEEN_TRADES = 30

# ==================== HYPERLIQUID SETTINGS ====================
# Paper bot doesn't need private key - uses read-only Info API
ENV_FILE = BASE_DIR / ".env"

# ==================== SOUND NOTIFICATIONS ====================
# Play sounds when trades open/close
ENABLE_SOUND_NOTIFICATIONS = True

# ==================== CONFIG VALIDATION ====================
def validate_config():
    """Validate paper trading configuration"""
    errors = []
    warnings = []
    
    # Ensure paper trading is enabled
    if LIVE_TRADING_ENABLED:
        errors.append("LIVE_TRADING_ENABLED must be False for paper trading!")
    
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
    
    # Validate margin
    if BASE_MARGIN_USD <= 0:
        errors.append(f"BASE_MARGIN_USD must be positive, got {BASE_MARGIN_USD}")
    
    # Validate initial balance
    if INITIAL_BALANCE <= 0:
        errors.append(f"INITIAL_BALANCE must be positive, got {INITIAL_BALANCE}")
    
    # Print results
    if errors:
        print("\n" + "=" * 70)
        print("❌ PAPER CONFIG V3 VALIDATION ERRORS:")
        for err in errors:
            print(f"  ❌ {err}")
        print("=" * 70)
        raise ValueError("Invalid paper trading configuration")
    
    if warnings:
        print("\n" + "=" * 70)
        print("⚠️  PAPER CONFIG V3 WARNINGS:")
        for warn in warnings:
            print(f"  ⚠️  {warn}")
        print("=" * 70)
    
    return True

# Validate on import
validate_config()

# ==================== V3 INFO BANNER ====================
if __name__ == "__main__":
    _margin_str = f"${BASE_MARGIN_USD}×({MARGIN_MULTIPLIER_POOR}-{MARGIN_MULTIPLIER_EXCELLENT}x)"
    print("\n" + "=" * 80)
    print("🚀 PAPER TRADING V3 CONFIG")
    print("=" * 80)
    print(f"💰 Balance: ${INITIAL_BALANCE:,.0f}")
    print(f"📊 Margin: {_margin_str}")
    print(f"🎯 TP/SL: {TAKE_PROFIT_PCT}%/{STOP_LOSS_PCT}%")
    print(f"⏱  Time exits: {MAX_TRADE_DURATION_HOURS}h hard / {TIME_STOP_BREAKEVEN_HOURS}h BE")
    print(f"⚡ Max Leverage: {MAX_LEVERAGE}x | Max Positions: {MAX_CONCURRENT_POSITIONS}")
    print(f"🚫 Blocked Coins: {', '.join(sorted(BLOCKED_COINS))}")
    print(f"👤 Blocked Wallets: {len(BLOCKED_TRADERS)}")
    print(f"📁 Output: paper_v3_*.csv")
    print("=" * 80 + "\n")
