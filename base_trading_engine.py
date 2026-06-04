#!/usr/bin/env python3
"""
Base Trading Engine - Shared logic for paper and live trading engines

All wallet performance scoring, position tracking, CSV management,
signal filtering, and margin calculations live here.

Subclasses must implement:
  - get_current_price(coin) -> float
  - _execute_open(signal, position_data) -> dict or None
  - _execute_close(position_id, position, exit_price, exit_reason) -> bool|None
      (return False if the position is still open on the exchange after the
       attempt, so close_position skips finalization and keeps it tracked;
       True/None means confirmed closed / simulated success → finalize)
  - _get_balance() -> float
  - _trade_id_prefix() -> str
"""

import pandas as pd
import json
import os
import threading
import time
from datetime import datetime
from pathlib import Path
from csv_utils import initialize_csv_with_schema, get_schema, safe_csv_append
from event_logger import EventLogger
from filter_stats_tracker import FilterStatsTracker


class BaseTradingEngine:
    """Shared trading engine logic — subclass for paper or live."""

    def __init__(self, config_module, silent=False):
        """
        Initialize base engine.

        Args:
            config_module: Config module (config_paper_v3, config_live, etc.)
            silent: If True, suppress initialization messages
        """
        self.config = config_module
        self.positions_lock = threading.Lock()

        # File paths
        self.positions_file = self.config.PAPER_POSITIONS_FILE if hasattr(self.config, 'PAPER_POSITIONS_FILE') else self.config.LIVE_POSITIONS_FILE
        self.trades_file = self.config.PAPER_TRADES_FILE if hasattr(self.config, 'PAPER_TRADES_FILE') else self.config.LIVE_TRADES_FILE
        self.portfolio_file = self.config.PAPER_PORTFOLIO_FILE if hasattr(self.config, 'PAPER_PORTFOLIO_FILE') else self.config.LIVE_PORTFOLIO_FILE
        self.trader_stats_file = self.config.PERFORMANCE_FILE

        # Trades-CSV read cache (Phase 2.3).
        # Objective: serve the many per-signal reads of trades_file (_is_scalper,
        # get_recent_trades -> performance score / margin tier) from memory instead
        # of re-reading the whole CSV each time.
        # Rationale: trades_file is our own append-only log, so the cache is only
        # stale if WE appended — and we invalidate on every append. TTL is a
        # secondary safety bound. Dependencies: time, config.TRADES_CACHE_SECONDS.
        # How to test: read twice within TTL with a read counter; second hits cache.
        self._trades_df_cache = None
        self._trades_df_cache_ts = 0.0

        # Initialize CSV files
        self._initialize_files()

        # Initialize position ID sequence
        self.position_seq = self._init_position_seq()

        # Load current positions
        self.open_positions = self._load_positions()

        # Initialize trader stats
        self.blocked_traders = set(self.config.BLOCKED_TRADERS) if hasattr(self.config, 'BLOCKED_TRADERS') else set()
        self.trader_stats = self._load_trader_stats()

        # Load premium wallets
        self.premium_wallets = self._load_premium_wallets()
        self.mirror_wallets = self._load_mirror_wallets()

        # Initialize event logger and filter stats tracker
        self.event_logger = EventLogger()
        self.filter_stats = FilterStatsTracker()

        # Trade cooldown tracking
        self.last_trade_time = {}
        self.last_trade_timestamp = None

        # Daily PnL tracking
        self.daily_pnl = 0.0

        # Market regime cache (lazy-init; refreshed every REGIME_CACHE_SECONDS)
        self._regime_cache = None
        self._regime_cache_ts = 0.0

    # ─── Abstract methods (subclasses must implement) ───────────────────

    def get_current_price(self, coin: str) -> float:
        """Get current price for a coin. Override in subclass."""
        raise NotImplementedError

    def _get_balance(self) -> float:
        """Get current account balance. Override in subclass."""
        raise NotImplementedError

    def _trade_id_prefix(self) -> str:
        """Return prefix for trade IDs. Override in subclass."""
        return "trade"

    # ─── CSV / File management ──────────────────────────────────────────

    def _initialize_files(self):
        """Initialize CSV files if they don't exist."""
        schema_map = {
            self.positions_file: 'live_positions.csv',
            self.trades_file: 'live_trades.csv',
            self.portfolio_file: 'live_portfolio.csv',
            self.trader_stats_file: 'live_trader_performance.csv',
        }
        for filepath, schema_name in schema_map.items():
            if not filepath.exists():
                initialize_csv_with_schema(filepath, get_schema(schema_name))

    def _load_positions(self) -> dict:
        """Load open positions from CSV.

        pandas reads any string column as object (str). For pure_mirror that
        means a stored "False" loads as a truthy string. Cast explicitly so
        the post-restart engine respects the flag the same way the in-memory
        engine does.
        """
        if not self.positions_file.exists():
            return {}
        df = pd.read_csv(self.positions_file)
        positions = {}
        for _, row in df.iterrows():
            if row['status'] != 'open':
                continue
            pos = row.to_dict()
            # Boolean coercion for pure_mirror (may be missing on legacy rows).
            raw = pos.get('pure_mirror')
            if raw is None or (isinstance(raw, float) and pd.isna(raw)):
                pos['pure_mirror'] = False
            elif isinstance(raw, bool):
                pos['pure_mirror'] = raw
            else:
                pos['pure_mirror'] = str(raw).strip().lower() == 'true'
            positions[row['position_id']] = pos
        return positions

    def _load_trader_stats(self) -> dict:
        """Load trader statistics from CSV."""
        if not self.trader_stats_file.exists():
            return {}
        df = pd.read_csv(self.trader_stats_file)
        stats = {}
        for _, row in df.iterrows():
            wallet = row['wallet_address']
            stats[wallet] = row.to_dict()
            if row.get('is_blocked', False):
                self.blocked_traders.add(wallet)
        return stats

    def _load_premium_wallets(self) -> dict:
        """Load premium wallets configuration from JSON."""
        from wallet_database_helpers import load_premium_wallets
        try:
            wallets_file = str(self.config.DATA_DIR / "live_trading_wallets.json")
            premium_wallets = load_premium_wallets(wallets_file)
            if premium_wallets:
                print(f"✨ Loaded {len(premium_wallets)} premium wallets")
            return premium_wallets
        except Exception as e:
            print(f"⚠️  Warning: Could not load premium wallets: {e}")
        return {}

    def _get_cached_regime(self):
        """Return cached BTC regime dict; refresh every REGIME_CACHE_SECONDS."""
        ttl = float(getattr(self.config, 'REGIME_CACHE_SECONDS', 300))
        now = time.time()
        if self._regime_cache is None or (now - self._regime_cache_ts) > ttl:
            try:
                from market_regime import detect_regime
                self._regime_cache = detect_regime()
                self._regime_cache_ts = now
            except Exception as e:
                print(f"  ⚠️ Regime detect failed: {e}")
                return None
        return self._regime_cache

    def _load_mirror_wallets(self) -> set:
        """Load addresses flagged pure_mirror=true. See helpers docstring."""
        from wallet_database_helpers import load_mirror_wallets
        try:
            wallets_file = str(self.config.DATA_DIR / "live_trading_wallets.json")
            mirrors = load_mirror_wallets(wallets_file)
            if mirrors:
                print(f"🪞 Loaded {len(mirrors)} pure-mirror wallets")
            return mirrors
        except Exception as e:
            print(f"⚠️  Warning: Could not load mirror wallets: {e}")
        return set()

    # ─── Position ID generation ─────────────────────────────────────────

    def _init_position_seq(self) -> int:
        """Initialize P##### sequence from existing positions CSV."""
        try:
            if not self.positions_file.exists():
                return 0
            df = pd.read_csv(self.positions_file, usecols=['position_id'])
            if df.empty:
                return 0
            nums = (
                df['position_id']
                .astype(str)
                .str.strip()
                .str.extract(r'^P(\d{1,})$')[0]
                .dropna()
                .astype(int)
            )
            return int(nums.max()) if not nums.empty else 0
        except Exception:
            return 0

    def _generate_position_id(self) -> str:
        """Generate unique position ID P######."""
        self.position_seq += 1
        return f"P{self.position_seq:06d}"

    def _generate_trade_id(self) -> str:
        """Generate unique trade ID."""
        timestamp = datetime.now().strftime('%Y%m%d_%H%M%S_%f')
        return f"{self._trade_id_prefix()}_{timestamp}"

    # ─── TP / SL calculation ────────────────────────────────────────────

    def _calculate_tp_sl(self, entry_price: float, direction: str, leverage: int) -> tuple:
        """
        Calculate TP and SL prices.

        SL is price-based (NOT divided by leverage) for copy trading.
        Dividing by leverage caused SL to fire on tiny price moves.
        """
        if entry_price <= 0:
            raise ValueError(f"Invalid entry price: {entry_price}")
        if direction not in ["LONG", "SHORT"]:
            raise ValueError(f"Invalid direction: {direction}")
        if leverage <= 0:
            raise ValueError(f"Invalid leverage: {leverage}")

        tp_price_pct = self.config.TAKE_PROFIT_PCT
        sl_price_pct = self.config.STOP_LOSS_PCT

        if direction == "LONG":
            tp_price = entry_price * (1 + tp_price_pct / 100)
            sl_price = entry_price * (1 - sl_price_pct / 100)
        else:  # SHORT
            tp_price = entry_price * (1 - tp_price_pct / 100)
            sl_price = entry_price * (1 + sl_price_pct / 100)

        return tp_price, sl_price

    # ─── Performance scoring ────────────────────────────────────────────

    def _get_trades_df_cached(self):
        """Return the trades CSV as a DataFrame, served from a short-TTL cache.

        Objective: collapse the repeated full-CSV reads on the per-signal hot path
        into one read per TTL window (or per trade, whichever is sooner).
        Rationale: the file is our own append-only log; _invalidate_trades_cache()
        is called on every append, so a cache hit can never miss one of our trades.
        Expected output: a pandas DataFrame (empty if the file is absent).
        How to test: call twice within TTL -> one disk read; append + invalidate ->
        next call re-reads.
        """
        now = time.time()
        ttl = float(getattr(self.config, 'TRADES_CACHE_SECONDS', 30))
        if self._trades_df_cache is not None and (now - self._trades_df_cache_ts) < ttl:
            return self._trades_df_cache
        if not self.trades_file.exists():
            df = pd.DataFrame()
        else:
            df = pd.read_csv(self.trades_file)
        self._trades_df_cache = df
        self._trades_df_cache_ts = now
        return df

    def _invalidate_trades_cache(self):
        """Drop the cached trades DataFrame so the next read reflects a fresh write.
        Called right after any append to trades_file."""
        self._trades_df_cache = None
        self._trades_df_cache_ts = 0.0

    def get_recent_trades(self, wallet_address: str, n: int = None) -> list:
        """Get the last N trades for a specific wallet."""
        if n is None:
            n = self.config.RECENT_TRADES_WINDOW
        if not self.trades_file.exists():
            return []
        df_trades = self._get_trades_df_cached()
        if df_trades.empty:
            return []
        wallet_trades = df_trades[df_trades['wallet_address'] == wallet_address]
        if len(wallet_trades) == 0:
            return []
        wallet_trades = wallet_trades.sort_values('closed_at', ascending=False)
        return wallet_trades.head(n).to_dict('records')

    def calculate_performance_score(self, wallet_address: str) -> float:
        """Calculate weighted performance score (0-100) for a wallet.

        Ghost trades (entry==exit, $0 PnL — P0 #3 API-blip artifacts) are
        excluded from win/loss accounting so a wallet recovered from the
        ghost-trade flush isn't permanently scored as Poor by the residue.
        """
        all_recent = self.get_recent_trades(wallet_address)
        if len(all_recent) == 0:
            return 50.0

        # Strip ghost trades; if everything remaining was a ghost, fall back
        # to the neutral 50.0 starting score (no usable signal).
        recent_trades = [t for t in all_recent if not self._is_ghost_trade(t)]
        if len(recent_trades) == 0:
            return 50.0

        winning_trades = [t for t in recent_trades if t['pnl'] > 0]
        losing_trades = [t for t in recent_trades if t['pnl'] < 0]
        num_wins = len(winning_trades)
        num_losses = len(losing_trades)
        total_trades = len(recent_trades)

        # Win/Loss Ratio Score (30%)
        if num_losses == 0:
            win_loss_ratio_score = 30.0
        elif num_wins == 0:
            win_loss_ratio_score = 0.0
        else:
            ratio = num_wins / num_losses
            win_loss_ratio_score = min(30.0, 15 + (ratio * 7.5))

        # Win Rate Score (15%)
        win_rate = (num_wins / total_trades) * 100
        win_rate_score = (win_rate / 100) * 15

        # Average PnL Score (45%)
        if num_wins > 0 and num_losses > 0:
            avg_win = sum(t['pnl'] for t in winning_trades) / num_wins
            avg_loss = abs(sum(t['pnl'] for t in losing_trades) / num_losses)
            if avg_loss > 0:
                profit_factor = avg_win / avg_loss
                pnl_score = min(45.0, max(0.0, (profit_factor - 0.5) * 45))
            else:
                pnl_score = 45.0
        elif num_wins > 0:
            pnl_score = 45.0
        else:
            pnl_score = 0.0

        # Consecutive Performance Score (10%)
        consecutive_wins = 0
        for trade in recent_trades:
            if trade['pnl'] > 0:
                consecutive_wins += 1
            else:
                break
        consecutive_score = min(10.0, consecutive_wins * 5)

        total_score = win_loss_ratio_score + win_rate_score + pnl_score + consecutive_score
        return min(100.0, max(0.0, total_score))

    # Performance tier names — one per margin multiplier bucket. Mapped from the
    # MARGIN_MULTIPLIER_* config so renaming/adding tiers stays local to config.
    TIER_PREMIUM   = "Premium"      # premium override (custom multiplier)
    TIER_EXCELLENT = "Excellent"    # score >= SCORE_THRESHOLD_EXCELLENT
    TIER_GOOD      = "Good"         # score >= SCORE_THRESHOLD_GOOD
    TIER_NORMAL    = "Normal"       # score >= SCORE_THRESHOLD_NORMAL (or fallback)
    TIER_POOR      = "under_obs"    # score < SCORE_THRESHOLD_NORMAL. Not labelled
                                    # "Poor" because truly poor wallets get
                                    # auto-blocked (≥2 consecutive losses); the
                                    # ones still in this bucket are early-sample
                                    # or recovering — under observation only.

    def calculate_margin_tier(self, wallet_address: str) -> tuple[float, str]:
        """Return (margin_multiplier, tier_name) for one wallet.

        Tier names follow the score → bucket mapping and remain stable across
        the loss-rate override and the insufficient-data fallback so the
        dashboard always has a one-word label for the engine's sizing decision.
        """
        # Premium wallets — custom multiplier, custom tier
        if hasattr(self, 'premium_wallets') and wallet_address in self.premium_wallets:
            mult = float(self.premium_wallets[wallet_address].get('margin_multiplier', 1.0))
            return mult, self.TIER_PREMIUM

        # Loss-rate guard — force Normal bucket regardless of score
        recent = self.get_recent_trades(wallet_address)
        if len(recent) >= 2:
            losses = sum(1 for t in recent if float(t.get('pnl', 0)) < 0)
            if (losses / len(recent)) > 0.5:
                return self.config.MARGIN_MULTIPLIER_NORMAL, self.TIER_NORMAL

        score = self.calculate_performance_score(wallet_address)
        recent_trades = self.get_recent_trades(wallet_address)

        # Insufficient sample — clamp to Normal/Poor based on score
        if len(recent_trades) < self.config.MIN_TRADES_FOR_SCALING:
            if score >= self.config.SCORE_THRESHOLD_NORMAL:
                return self.config.MARGIN_MULTIPLIER_NORMAL, self.TIER_NORMAL
            return self.config.MARGIN_MULTIPLIER_POOR, self.TIER_POOR

        # Full score-based bucketing
        if score >= self.config.SCORE_THRESHOLD_EXCELLENT:
            return self.config.MARGIN_MULTIPLIER_EXCELLENT, self.TIER_EXCELLENT
        if score >= self.config.SCORE_THRESHOLD_GOOD:
            return self.config.MARGIN_MULTIPLIER_GOOD, self.TIER_GOOD
        if score >= self.config.SCORE_THRESHOLD_NORMAL:
            return self.config.MARGIN_MULTIPLIER_NORMAL, self.TIER_NORMAL
        return self.config.MARGIN_MULTIPLIER_POOR, self.TIER_POOR

    def calculate_margin_multiplier(self, wallet_address: str) -> float:
        """Calculate margin multiplier based on wallet performance.

        Backward-compatible thin wrapper around calculate_margin_tier — most
        callers want just the float multiplier and not the tier name.
        """
        return self.calculate_margin_tier(wallet_address)[0]

    # ─── Safety checks ──────────────────────────────────────────────────

    def check_daily_loss_limit(self) -> bool:
        """Check if daily loss limit has been exceeded. Returns True if OK."""
        current_balance = self._get_balance()
        self.daily_pnl = current_balance - self.daily_start_balance

        if self.daily_pnl <= -self.max_daily_loss_usd:
            message = f"DAILY LOSS LIMIT: ${self.daily_pnl:.2f} / ${self.max_daily_loss_usd:.2f} limit"
            print(f"\n🚫 {message}")
            self.event_logger.log_safety_alert(
                'daily_loss_limit', message,
                {'daily_pnl': self.daily_pnl, 'limit': self.max_daily_loss_usd}
            )
            return False

        loss_pct = (abs(self.daily_pnl) / self.daily_start_balance) * 100
        if self.daily_pnl < 0 and loss_pct >= self.config.MAX_DAILY_LOSS_PCT:
            message = f"DAILY LOSS %: {loss_pct:.1f}% / {self.config.MAX_DAILY_LOSS_PCT}% limit"
            print(f"\n🛑 {message}")
            self.event_logger.log_safety_alert(
                'daily_loss_pct_limit', message,
                {'daily_pnl': self.daily_pnl, 'loss_pct': loss_pct, 'limit': self.config.MAX_DAILY_LOSS_PCT}
            )
            return False

        return True

    def check_account_balance(self) -> bool:
        """Check if account balance is above minimum. Returns True if OK."""
        current_balance = self._get_balance()
        if current_balance < self.config.MIN_ACCOUNT_BALANCE:
            message = f"BALANCE TOO LOW: ${current_balance:.2f} / ${self.config.MIN_ACCOUNT_BALANCE} minimum"
            print(f"\n🛑 {message}")
            self.event_logger.log_safety_alert(
                'balance_too_low', message,
                {'current_balance': current_balance, 'minimum': self.config.MIN_ACCOUNT_BALANCE}
            )
            return False
        return True

    # ─── Scalper detection ──────────────────────────────────────────────

    def _is_scalper(self, wallet_address: str) -> bool:
        """Check if a trader is a scalper (closes positions too quickly)."""
        if not self.trades_file.exists():
            return False
        try:
            df = self._get_trades_df_cached()
            if df.empty:
                return False
            wallet_trades = df[df['wallet_address'] == wallet_address].copy()
            min_trades = getattr(self.config, 'MIN_TRADES_FOR_HOLD_TIME_CHECK', 3)
            if len(wallet_trades) < min_trades:
                return False
            wallet_trades['duration_seconds'] = pd.to_numeric(wallet_trades['duration_seconds'], errors='coerce')
            avg_hold_seconds = wallet_trades['duration_seconds'].mean()
            avg_hold_minutes = avg_hold_seconds / 60
            min_hold = getattr(self.config, 'MIN_AVG_HOLD_TIME_MINUTES', 10)
            return avg_hold_minutes < min_hold
        except Exception:
            return False

    # ─── Signal filtering ───────────────────────────────────────────────

    def _check_signal_filters(self, signal: dict) -> bool:
        """
        Run all signal filters. Returns True if signal should be SKIPPED.
        Records filter stats automatically.
        """
        wallet_address = signal['wallet_address']
        coin = signal['coin']
        direction = signal['direction']
        sig_id = signal.get('SignID', '')
        tag = self._log_tag()

        # Trade mode filter
        if self.config.TRADE_MODE == "LONG_ONLY" and direction == "SHORT":
            self.filter_stats.record_signal()
            self.filter_stats.record_filter('mode_filter')
            print(f"  ⏭️ [{tag}] [{sig_id}] Skipped {coin} BUY — reason: mode_filter ({self.config.TRADE_MODE})")
            return True
        elif self.config.TRADE_MODE == "SHORT_ONLY" and direction == "LONG":
            self.filter_stats.record_signal()
            self.filter_stats.record_filter('mode_filter')
            print(f"  ⏭️ [{tag}] Skipped {coin} BUY — reason: mode_filter ({self.config.TRADE_MODE})")
            return True

        # Blocked coins
        if hasattr(self.config, 'BLOCKED_COINS') and coin in self.config.BLOCKED_COINS:
            self.filter_stats.record_signal()
            self.filter_stats.record_filter('blocked_coin')
            print(f"  ⏭️ [{tag}] [{sig_id}] Skipped {coin} BUY — reason: blocked_coin")
            return True

        # Blocked coin+direction combos
        if hasattr(self.config, 'BLOCKED_COIN_DIRECTIONS') and (coin, direction) in self.config.BLOCKED_COIN_DIRECTIONS:
            self.filter_stats.record_signal()
            self.filter_stats.record_filter('blocked_coin_dir')
            print(f"  ⏭️ [{tag}] [{sig_id}] Skipped {coin} {direction} — reason: blocked_coin_dir")
            return True

        # Market regime filter (normal or reverse). Both flags False = disabled.
        normal_on = getattr(self.config, 'ENABLE_MARKET_REGIME_FILTER', False)
        reverse_on = getattr(self.config, 'ENABLE_REVERSE_REGIME_FILTER', False)
        if normal_on or reverse_on:
            regime_data = self._get_cached_regime()
            if regime_data is not None:
                from market_regime import should_allow_signal
                allow, reason = should_allow_signal(regime_data, direction, reverse=reverse_on)
                if not allow:
                    self.filter_stats.record_signal()
                    self.filter_stats.record_filter('regime_filter')
                    print(f"  ⏭️ [{tag}] [{sig_id}] Skipped {coin} {direction} — {reason}")
                    return True

        # Blocked wallet
        if getattr(self.config, 'ENABLE_BLOCKED_WALLET_FILTER', True) and wallet_address in self.blocked_traders:
            self.filter_stats.record_signal()
            self.filter_stats.record_filter('blocked_wallet')
            print(f"  ⏭️ [{tag}] [{sig_id}] Skipped {coin} BUY — reason: blocked_wallet")
            return True

        # Minimum position value
        position_value = signal.get('position_value', 0)
        min_value = getattr(self.config, 'MIN_SIGNAL_VALUE_USD', 0)
        if position_value < min_value:
            self.filter_stats.record_signal()
            self.filter_stats.record_filter('low_value')
            print(f"  ⏭️ [{tag}] [{sig_id}] Skipped {coin} BUY — reason: low_value (${position_value:.0f} < ${min_value:.0f})")
            return True

        # Scalper filter
        if hasattr(self.config, 'ENABLE_SCALPER_FILTERING') and self.config.ENABLE_SCALPER_FILTERING:
            if self._is_scalper(wallet_address):
                self.filter_stats.record_signal()
                self.filter_stats.record_filter('scalper')
                min_hold = getattr(self.config, 'MIN_AVG_HOLD_TIME_MINUTES', 0)
                print(f"  ⏭️ [{tag}] [{sig_id}] Skipped {coin} BUY — reason: scalper (avg hold < {min_hold}m)")
                return True

        # Cooldown timer
        cooldown_key = (wallet_address, coin)
        current_time = time.time()
        min_time_between_trades = getattr(self.config, 'MIN_TIME_BETWEEN_TRADES', 30)
        if cooldown_key in self.last_trade_time:
            time_since_last_trade = current_time - self.last_trade_time[cooldown_key]
            if time_since_last_trade < min_time_between_trades:
                self.filter_stats.record_signal()
                self.filter_stats.record_filter('cooldown')
                wait_left = int(min_time_between_trades - time_since_last_trade)
                print(f"  ⏭️ [{tag}] [{sig_id}] Skipped {coin} BUY — reason: cooldown ({wait_left}s left)")
                return True

        # Global position limit
        max_concurrent = getattr(self.config, 'MAX_CONCURRENT_POSITIONS', 20)
        if len(self.open_positions) >= max_concurrent:
            self.filter_stats.record_signal()
            self.filter_stats.record_filter('max_positions_total')
            print(f"  ⏭️ [{tag}] [{sig_id}] Skipped {coin} BUY — reason: max_positions_total ({len(self.open_positions)}/{max_concurrent})")
            return True

        # Per-wallet position limit
        wallet_positions_count = sum(
            1 for pos in self.open_positions.values()
            if pos['wallet_address'] == wallet_address
        )
        max_per_wallet = getattr(self.config, 'MAX_POSITIONS_PER_WALLET', 3)
        if wallet_positions_count >= max_per_wallet:
            self.filter_stats.record_signal()
            self.filter_stats.record_filter('max_positions_wallet')
            print(f"  ⏭️ [{tag}] [{sig_id}] Skipped {coin} BUY — reason: max_positions_wallet ({wallet_positions_count}/{max_per_wallet})")
            return True

        # Per-coin-per-wallet limit
        coin_positions_for_wallet = sum(
            1 for pos in self.open_positions.values()
            if pos['wallet_address'] == wallet_address and pos['coin'] == coin
        )
        max_per_coin = getattr(self.config, 'MAX_POSITIONS_PER_COIN_PER_WALLET', 1)
        if coin_positions_for_wallet >= max_per_coin:
            self.filter_stats.record_signal()
            self.filter_stats.record_filter('max_positions_coin')
            print(f"  ⏭️ [{tag}] [{sig_id}] Skipped {coin} BUY — reason: max_positions_coin ({coin_positions_for_wallet}/{max_per_coin})")
            return True

        return False  # All filters passed

    # ─── Signal processing ──────────────────────────────────────────────

    def process_signal(self, signal: dict):
        """Process a trading signal."""
        signal_type = signal['signal_type']

        if signal_type == 'BUY':
            self.open_position(signal)

        elif signal_type == 'SELL':
            direction = signal.get('direction', 'UNKNOWN')
            wallet = signal['wallet_address']
            coin = signal['coin']

            for pos_id, pos in list(self.open_positions.items()):
                if (
                    pos['wallet_address'] == wallet and
                    pos['coin'] == coin and
                    pos['direction'] == direction
                ):
                    current_price = self.get_current_price(coin)
                    if current_price == 0:
                        current_price = pos['entry_price']
                    tag = self._log_tag()
                    print(f"  📍 [{tag}] Wallet closed {coin} {direction} - closing our matching position")
                    self.close_position(pos_id, current_price, "Wallet Closed Position")
                    return

            tag = self._log_tag()
            print(f"  ⚠️  [{tag}] Wallet closed {coin} {direction} - no matching position (we weren't in this trade)")

    # ─── Position management (shared parts) ─────────────────────────────

    def open_position(self, signal: dict):
        """
        Open a new position. Runs filters then delegates to subclass.

        Subclasses should call super().open_position(signal) or
        call _check_signal_filters() themselves and then do their
        execution logic.
        """
        # Safety checks
        if not self.check_account_balance():
            return
        if not self.check_daily_loss_limit():
            return

        # Run signal filters
        if self._check_signal_filters(signal):
            return  # Filtered out

        wallet_address = signal['wallet_address']
        coin = signal['coin']
        direction = signal['direction']
        original_leverage = signal['leverage']

        # CROSS-source positions get a tighter cap. We trade ISOLATED, so a
        # CROSS-source wallet can hold drawdowns that would liquidate us at
        # the same leverage. Unknown margin_type also takes the tighter cap.
        source_margin_type = str(signal.get('margin_type', '')).lower()
        cross_cap = getattr(self.config, 'MAX_LEVERAGE_CROSS_SOURCE', self.config.MAX_LEVERAGE)
        effective_cap = self.config.MAX_LEVERAGE if source_margin_type == 'isolated' else cross_cap
        leverage = int(min(original_leverage, effective_cap))

        # Calculate dynamic margin
        multiplier = self.calculate_margin_multiplier(wallet_address)
        margin_used = self.config.BASE_MARGIN_USD * multiplier

        # Hard per-copy margin ceiling (burn-in safety). Premium wallets carry
        # margin_multiplier up to 3.5, which at any BASE would otherwise blow
        # past the configured test cap. Defaults to +inf when unset so paper
        # and pre-burn-in configs are unaffected.
        max_margin = getattr(self.config, 'MAX_MARGIN_PER_COPY_USD', float('inf'))
        if margin_used > max_margin:
            margin_used = max_margin

        # Validate margin
        if margin_used <= 0:
            print(f"  ❌ Invalid margin calculated: ${margin_used:.2f}")
            return
        if margin_used > self.portfolio['balance'] * 0.5:
            print(f"  ❌ Margin ${margin_used:.2f} exceeds 50% of balance ${self.portfolio['balance']:.2f}")
            return

        # Log margin info
        tag = self._log_tag()
        if wallet_address in self.premium_wallets:
            reason = self.premium_wallets[wallet_address].get('reason', 'Premium wallet')
            print(f"  ✨ Premium Wallet: {multiplier:.1f}x margin (${margin_used:.2f}) - {reason}")
        else:
            score = self.calculate_performance_score(wallet_address)
            recent_trades = self.get_recent_trades(wallet_address)
            num_trades = len(recent_trades)
            if num_trades >= self.config.MIN_TRADES_FOR_SCALING:
                print(f"  📊 Dynamic Margin: {multiplier}x | Score: {score:.1f}/100 | Recent trades: {num_trades}")

        # Get current price
        current_price = self.get_current_price(coin)
        if current_price == 0:
            current_price = signal.get('entry_price', 0)
        if current_price == 0:
            print(f"  ❌ Could not get price for {coin}")
            return

        # Calculate position size
        position_value = margin_used * leverage
        size = position_value / current_price

        if size <= 0:
            print(f"  ❌ Invalid position size: {size}")
            return

        # Min-notional pre-skip: Hyperliquid rejects orders below ~$10 notional.
        # At low leverage a small-multiplier copy can fall under that floor, so
        # skip it cleanly here BEFORE hitting the exchange instead of eating a
        # server-side rejection. Default 0.0 ⇒ paper/unset configs unaffected.
        min_notional = getattr(self.config, 'MIN_ORDER_NOTIONAL_USD', 0.0)
        if position_value < min_notional:
            print(f"  ⏭️ Skipped {coin} {direction} — below min notional "
                  f"(${position_value:.2f} < ${min_notional:.2f}); margin ${margin_used:.2f} × {leverage}x too small")
            return

        # Calculate TP and SL
        tp_price, sl_price = self._calculate_tp_sl(current_price, direction, leverage)

        # Generate position ID
        position_id = self._generate_position_id()

        # Pure-mirror flag — if the source wallet is in self.mirror_wallets,
        # the paper engine will skip TP/SL/trailing and only enforce the
        # catastrophic-only emergency stop (config.MIRROR_EMERGENCY_CLOSE_PCT).
        # config.FORCE_PURE_MIRROR forces this on regardless of wallet config.
        # Stamped at open time so downstream position-management code can
        # branch on a per-position field without re-reading wallet metadata.
        is_mirror = (
            getattr(self.config, 'FORCE_PURE_MIRROR', False)
            or wallet_address.lower() in getattr(self, 'mirror_wallets', set())
        )

        # Build position data for subclass execution
        position_data = {
            'position_id': position_id,
            'wallet_address': wallet_address,
            'coin': coin,
            'direction': direction,
            'size': size,
            'leverage': leverage,
            'source_leverage': int(original_leverage) if original_leverage else 0,
            'entry_price': current_price,
            'margin_used': margin_used,
            'tp_price': tp_price,
            'sl_price': sl_price,
            'original_sl_price': sl_price,
            'highest_price': current_price,
            'lowest_price': current_price,
            'opened_at': datetime.now().isoformat(),
            'status': 'open',
            'pure_mirror': is_mirror,
        }

        # Let subclass handle actual execution
        result = self._execute_open(signal, position_data)
        if result is None:
            return  # Execution failed

        # Merge any subclass-provided fields (order IDs, filled price, etc.)
        position_data.update(result)

        # Save position
        with self.positions_lock:
            self.open_positions[position_id] = position_data
            # Track margin allocation symmetrically with _update_portfolio_on_close.
            # Without this, opens silently grow real margin usage while the
            # portfolio dict never reflects it — the Margin-alignment QA check
            # was perma-failing because of this.
            self.portfolio['margin_used'] += margin_used

        df = pd.DataFrame([position_data])
        expected_columns = get_schema('live_positions.csv')
        safe_csv_append(df, self.positions_file, expected_columns, validate_schema=False)

        # Update cooldown
        self.last_trade_time[(wallet_address, coin)] = time.time()
        self.last_trade_timestamp = time.time()

        # Record stats and event
        self.filter_stats.record_signal()
        self.filter_stats.record_position_opened()
        self.event_logger.log_position_opened(
            coin, direction, size, leverage, margin_used,
            position_data['entry_price'], wallet_address
        )

        # Print confirmation
        emoji = '🟢' if direction == 'LONG' else '🔴'
        print(f"  {emoji} [{tag}] [{position_id}] Opening {coin} {direction} {size:.4f}@${position_data['entry_price']:,.2f} ({leverage}x, ${margin_used:.0f})")

        # Sound notification
        self._notify_trade_opened()

        # Telegram notification (best-effort; never interrupts trading).
        # Boundary we understand: a push failure must not abort an open, so the
        # notifier swallows its own errors and we guard the import too (paper
        # config has no TELEGRAM_* keys -> notifier no-ops silently).
        try:
            import LIQ_telegram_notifier as _tg
            _tg.notify_trade_opened(self.config, position_data)
        except Exception as e:
            print(f"  ⚠️ Telegram open-notify skipped: {e}")

    def _notify_trade_opened(self):
        """Play sound notification on trade open. Override in subclass."""
        pass

    def _notify_trade_close(self, pnl: float):
        """Play sound notification on trade close. Override in subclass."""
        pass

    def close_position(self, position_id: str, exit_price: float, exit_reason: str):
        """Close a position. Delegates execution to subclass."""
        if position_id not in self.open_positions:
            print(f"  ⚠️ Position {position_id} not found")
            return

        position = self.open_positions[position_id]
        coin = position['coin']
        direction = position['direction']
        size = position['size']
        tag = self._log_tag()

        print(f"  🔴 [{tag}] Closing {coin} {direction} {size:.4f} - {exit_reason}")

        # Let subclass handle actual execution. It returns False only when the
        # exchange still shows the position open after the attempt (failed or
        # phantom close). In that case we must NOT finalize — booking the trade
        # and dropping it from open_positions here is exactly what orphaned live
        # positions before (bot thinks closed, exchange still open). Keep it
        # tracked so the next cycle retries and keeps managing TP/SL/mirror.
        # (None == legacy/simulated success; only an explicit False aborts.)
        if self._execute_close(position_id, position, exit_price, exit_reason) is False:
            print(f"  ⛔ [{tag}] Close NOT finalized for {coin} — exchange still "
                  f"shows position open; keeping tracked for retry")
            return

        # Calculate PnL
        entry_price = position['entry_price']
        leverage = position['leverage']
        margin_used = position['margin_used']

        # Defense in depth: an invalid (0/negative) exit price would make
        # price_change_pct = -/+1.0 and book +/- the full notional. A real
        # asset never trades at 0, so treat it as a missing fill and fall back
        # to entry price (PnL ~0) rather than fabricating a notional-sized PnL.
        if not exit_price or exit_price <= 0:
            print(f"  ⚠️ [{tag}] Invalid exit_price {exit_price} for {coin} - "
                  f"using entry_price {entry_price} (PnL set to ~0)")
            exit_price = entry_price

        if direction == "LONG":
            price_change_pct = (exit_price - entry_price) / entry_price
        else:
            price_change_pct = (entry_price - exit_price) / entry_price

        pnl = price_change_pct * leverage * margin_used

        # Calculate duration
        opened_at = datetime.fromisoformat(position['opened_at'])
        closed_at = datetime.now()
        duration_seconds = (closed_at - opened_at).total_seconds()

        # Create trade record
        trade = {
            'trade_id': self._generate_trade_id(),
            'position_id': position_id,
            'wallet_address': position['wallet_address'],
            'coin': coin,
            'direction': direction,
            'size': size,
            'leverage': leverage,
            'source_leverage': position.get('source_leverage', leverage),
            'entry_price': entry_price,
            'exit_price': exit_price,
            'margin_used': margin_used,
            'pnl': pnl,
            'exit_reason': exit_reason,
            'opened_at': position['opened_at'],
            'closed_at': closed_at.isoformat(),
            'duration_seconds': duration_seconds,
            'position_order_id': position.get('position_order_id'),
            'sl_order_id': position.get('sl_order_id')
        }

        # Save trade
        df = pd.DataFrame([trade])
        expected_columns = get_schema('live_trades.csv')
        safe_csv_append(df, self.trades_file, expected_columns, validate_schema=False)
        self._invalidate_trades_cache()  # next read must see this just-written trade

        self.last_trade_timestamp = time.time()

        # Update position status. Coerce the column to object first: if the CSV
        # was read back with an all-empty/NaN 'status' (float dtype), assigning
        # the string 'closed' raises pandas LossySetitemError.
        position['status'] = 'closed'
        df_pos = pd.read_csv(self.positions_file)
        if 'status' in df_pos.columns:
            df_pos['status'] = df_pos['status'].astype('object')
        df_pos.loc[df_pos['position_id'] == position_id, 'status'] = 'closed'
        df_pos.to_csv(self.positions_file, index=False)

        # Remove from open positions
        with self.positions_lock:
            del self.open_positions[position_id]

        # Update portfolio (subclass can override if needed)
        self._update_portfolio_on_close(pnl, margin_used)

        # Update trader stats
        if self.config.ENABLE_TRADER_FILTERING:
            self._update_trader_stats(position['wallet_address'], pnl)

        # One-shot blowup block: any Mirror Emergency SL hit auto-blocks the
        # wallet regardless of streak. The streak rule misses single-trade
        # disasters that follow a winner (2026-05-23: three -$45 HYPE-SHORT
        # blowups all preceded by a win, so cons_losses never reached 2).
        wallet_addr = position['wallet_address']
        if (exit_reason.startswith('Mirror Emergency SL')
                and wallet_addr not in self.blocked_traders):
            self.blocked_traders.add(wallet_addr)
            self._persist_wallet_block(wallet_addr)
            tag = self._log_tag()
            print(f"  ⛔ [{tag}] Trader {wallet_addr[:10]}... auto-blocked "
                  f"(Mirror Emergency SL one-shot blowup: ${pnl:+.2f})")
            self.event_logger.log_trader_blocked(
                wallet_addr,
                f"Mirror Emergency SL one-shot (${pnl:+.2f})",
                {'exit_reason': exit_reason, 'pnl': pnl}
            )

        # Log event
        pnl_pct = (pnl / margin_used) * 100 if margin_used > 0 else 0
        self.event_logger.log_position_closed(
            coin, direction, pnl, pnl_pct, exit_reason, position['wallet_address']
        )

        # Sound notification
        self._notify_trade_close(pnl)

        # Telegram notification (best-effort; never interrupts trading).
        # `trade` carries the full closed-trade record incl. realized pnl.
        try:
            import LIQ_telegram_notifier as _tg
            _tg.notify_trade_closed(self.config, trade)
        except Exception as e:
            print(f"  ⚠️ Telegram close-notify skipped: {e}")

        pnl_emoji = "💰" if pnl > 0 else "💸"
        print(f"     {pnl_emoji} [{tag}] ${pnl:+.2f} ({pnl_pct:+.1f}%)")

    def _update_portfolio_on_close(self, pnl: float, margin_used: float):
        """Update portfolio after closing a position. Override in subclass if needed."""
        self.portfolio['margin_used'] -= margin_used
        self.portfolio['balance'] += pnl
        self.portfolio['equity'] = self.portfolio['balance'] + self.portfolio.get('unrealized_pnl', 0.0)
        self.portfolio['realized_pnl'] += pnl

    def _notify_trade_close(self, pnl: float):
        """Play sound notification on trade close. Override in subclass."""
        pass

    # ─── Trader stats ───────────────────────────────────────────────────

    # Ghost-trade signature: pnl == 0 AND entry_price == exit_price.
    # These happen when an API blip causes get_current_price to return a stale
    # value and the close fires in the same cycle the position opened (P0 #3,
    # fixed in hyperliquid_api*.py but kept as a defensive guard here so the
    # next regression in the price path doesn't re-auto-block a healthy book).
    _GHOST_PNL_TOLERANCE = 0.001

    @classmethod
    def _is_ghost_trade(cls, trade) -> bool:
        try:
            pnl = float(trade['pnl'])
            entry = float(trade['entry_price'])
            exit_ = float(trade['exit_price'])
        except (KeyError, TypeError, ValueError):
            return False
        return abs(pnl) < cls._GHOST_PNL_TOLERANCE and entry == exit_

    def _build_stats_dict(self, wallet_address: str, wallet_trades) -> dict:
        """Build the core stats dict from a wallet_trades DataFrame slice.

        Used by both _update_trader_stats (base) and the live override so
        the shared fields are computed in one place. Ghost trades (entry==exit,
        $0 PnL) are excluded from win/loss counts AND the consecutive-loss
        streak — they're API-blip artifacts, not real trading outcomes.
        """
        if len(wallet_trades) == 0:
            return {
                'wallet_address': wallet_address,
                'total_trades': 0, 'winning_trades': 0, 'losing_trades': 0,
                'consecutive_losses': 0, 'total_pnl': 0.0,
                'total_wins_pnl': 0.0, 'total_losses_pnl': 0.0,
                'is_blocked': False, 'last_updated': datetime.now().isoformat()
            }

        # Drop ghost trades from the slice used for win/loss/streak metrics.
        # They still count toward total_trades + total_pnl (pnl is 0 anyway)
        # so the CSV row count and the per-wallet realized PnL stay accurate.
        ghost_mask = wallet_trades.apply(self._is_ghost_trade, axis=1)
        real_trades = wallet_trades[~ghost_mask] if ghost_mask.any() else wallet_trades

        wins = real_trades[real_trades['pnl'] > 0]
        losses = real_trades[real_trades['pnl'] < 0]

        consecutive_losses = 0
        for _, trade in real_trades.sort_values('closed_at', ascending=False).iterrows():
            if trade['pnl'] < 0:
                consecutive_losses += 1
            elif trade['pnl'] > 0:
                break
            # pnl == 0 in a non-ghost trade (different entry/exit yielding $0)
            # is rare; treat as neutral — neither breaks the streak nor extends it.

        return {
            'wallet_address': wallet_address,
            'total_trades': int(len(wallet_trades)),
            'winning_trades': int(len(wins)),
            'losing_trades': int(len(losses)),
            'consecutive_losses': consecutive_losses,
            'total_pnl': float(wallet_trades['pnl'].sum()),
            'total_wins_pnl': float(wins['pnl'].sum()) if len(wins) > 0 else 0.0,
            'total_losses_pnl': float(abs(losses['pnl'].sum())) if len(losses) > 0 else 0.0,
            'is_blocked': wallet_address in self.blocked_traders,
            'last_updated': datetime.now().isoformat()
        }

    def _update_trader_stats(self, wallet_address: str, pnl: float):
        """Update trader performance statistics."""
        trades_df = pd.read_csv(self.trades_file)
        wallet_trades = trades_df[trades_df['wallet_address'] == wallet_address]

        stats = self._build_stats_dict(wallet_address, wallet_trades)

        self.trader_stats[wallet_address] = stats

        # Persist stats to performance CSV (so blocking survives restart)
        self._save_trader_stats()

        # Refresh persisted score in live_trading_wallets.json on every close (N=1).
        # Cheap (~1 small JSON write per trade close) and keeps external consumers
        # of the JSON in sync with the bot's in-memory score.
        try:
            fresh_score = self.calculate_performance_score(wallet_address)
            self._persist_wallet_score(wallet_address, fresh_score, len(wallet_trades))
        except Exception as e:
            print(f"  ⚠️ Score persist skipped: {e}")

        # Check blocking rule
        if stats['consecutive_losses'] >= self.config.STOP_IF_CONSECUTIVE_LOSSES and not stats['is_blocked']:
            stats['is_blocked'] = True
            self.blocked_traders.add(wallet_address)
            # Persist block to wallet DB
            self._persist_wallet_block(wallet_address)
            tag = self._log_tag()
            print(f"  ⛔ [{tag}] Trader {wallet_address[:10]}... blocked ({stats['consecutive_losses']} consecutive losses)")
            self.event_logger.log_trader_blocked(
                wallet_address,
                f"{stats['consecutive_losses']} consecutive losses",
                {'consecutive_losses': stats['consecutive_losses'],
                 'winning_trades': stats['winning_trades'],
                 'losing_trades': stats['losing_trades']}
            )
            # Re-save stats with is_blocked=True
            self._save_trader_stats()

    def _save_trader_stats(self):
        """Persist trader stats to performance CSV."""
        if not self.trader_stats:
            return
        try:
            df = pd.DataFrame(list(self.trader_stats.values()))
            df.to_csv(self.trader_stats_file, index=False)
        except Exception as e:
            print(f"  ⚠️ Failed to save trader stats: {e}")

    def _bot_label(self) -> str:
        """Identifier written into metadata.modified_by, distinguishing bot writes from cron."""
        return getattr(self.config, '__name__', 'bot_runtime')

    def _atomic_json_write(self, path: Path, data) -> None:
        """Write JSON via tmp file + os.replace so a crash mid-write can't corrupt the file."""
        tmp = path.with_suffix(path.suffix + '.tmp')
        with open(tmp, 'w') as f:
            json.dump(data, f, indent=2)
        os.replace(tmp, path)

    def _persist_wallet_block(self, wallet_address: str):
        """Mark wallet as blocked in live_trading_wallets.json."""
        try:
            wallets_file = self.config.DATA_DIR / "live_trading_wallets.json"
            if not wallets_file.exists():
                return
            with open(wallets_file, 'r') as f:
                data = json.load(f)
            wallets = data.get('wallets', {})
            entry = wallets.get(wallet_address) or wallets.get(wallet_address.lower())
            if entry is None:
                return
            if entry.get('status') == 'blocked' and entry.get('performance_snapshot', {}).get('is_blocked'):
                return  # already blocked; idempotent no-op
            entry['status'] = 'blocked'
            entry.setdefault('performance_snapshot', {})['is_blocked'] = True
            now_iso = datetime.now().isoformat()
            entry.setdefault('metadata', {})
            entry['metadata']['last_modified'] = now_iso
            entry['metadata']['modified_by'] = self._bot_label()
            self._atomic_json_write(wallets_file, data)
            print(f"  💾 Persisted block to live_trading_wallets.json")
        except Exception as e:
            print(f"  ⚠️ Failed to persist wallet block: {e}")

    def _persist_wallet_score(self, wallet_address: str, score: float, recent_trades_count: int):
        """Refresh performance_score block + margin_multiplier in live_trading_wallets.json.

        Writes both the score block (audit trail of the scoring computation) and
        the live margin_multiplier the engine WILL use on this wallet's next open.
        Before this method also persisted the multiplier, the JSON's
        margin_multiplier field stayed at its 1.0 import-time default and the
        dashboard had no way to display the engine's real sizing decision.
        """
        try:
            wallets_file = self.config.DATA_DIR / "live_trading_wallets.json"
            if not wallets_file.exists():
                return
            with open(wallets_file, 'r') as f:
                data = json.load(f)
            wallets = data.get('wallets', {})
            entry = wallets.get(wallet_address) or wallets.get(wallet_address.lower())
            if entry is None:
                return
            now_iso = datetime.now().isoformat()
            ps = entry.setdefault('performance_score', {})
            ps['total_score'] = float(score)
            ps['recent_trades_count'] = int(recent_trades_count)
            ps['last_calculated'] = now_iso
            ps['insufficient_data'] = recent_trades_count < getattr(self.config, 'MIN_TRADES_FOR_SCALING', 3)
            # Persist the live multiplier + tier name so the dashboard + downstream
            # consumers see exactly what the engine is using to size this wallet's
            # trades, with a one-word label for the bucket (Excellent/Good/Normal/
            # Poor/Premium).
            try:
                mult, tier = self.calculate_margin_tier(wallet_address)
                entry['margin_multiplier'] = float(mult)
                ps['tier'] = tier
            except Exception as e:
                # Multiplier calc shouldn't break the persist; log and continue.
                print(f"  ⚠️ margin_multiplier persist skipped for {wallet_address[:10]}…: {e}")
            entry.setdefault('metadata', {})
            entry['metadata']['last_modified'] = now_iso
            entry['metadata']['modified_by'] = self._bot_label()
            self._atomic_json_write(wallets_file, data)
        except Exception as e:
            print(f"  ⚠️ Failed to persist wallet score: {e}")

    # ─── Portfolio snapshot ─────────────────────────────────────────────

    def save_portfolio_snapshot(self):
        """Save current portfolio state."""
        snapshot = {
            'timestamp': datetime.now().isoformat(),
            'balance': self.portfolio['balance'],
            'equity': self.portfolio['equity'],
            'margin_used': self.portfolio['margin_used'],
            'unrealized_pnl': self.portfolio.get('unrealized_pnl', 0.0),
            'realized_pnl': self.portfolio.get('realized_pnl', 0.0),
            'total_trades': len(self._get_trades_df_cached()),  # cached: snapshot runs every tick
            'open_positions': len(self.open_positions),
            'daily_pnl': self.daily_pnl
        }
        df = pd.DataFrame([snapshot])
        df.to_csv(self.portfolio_file, mode='a', header=False, index=False)

    # ─── Helpers ─────────────────────────────────────────────────────────

    def _log_tag(self) -> str:
        """Return log tag prefix. Override in subclass."""
        return "ENGINE"
