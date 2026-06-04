#!/usr/bin/env python3
"""
🌙 Live Trading Engine - Execute REAL trades based on wallet signals
⚠️ REAL MONEY AT RISK ⚠️

Executes actual trades on Hyperliquid based on copy trading signals.
Inherits shared logic from BaseTradingEngine.
"""

import json
import time
import pandas as pd
from datetime import datetime
from pathlib import Path
from hyperliquid_live import HyperliquidLive
import config_live as config
from csv_utils import get_schema, safe_csv_append
from base_trading_engine import BaseTradingEngine


class LiveTradingEngine(BaseTradingEngine):
    """Execute live trades on Hyperliquid based on wallet signals"""

    def __init__(self, silent=False):
        # Validate live trading mode
        if not config.LIVE_TRADING_ENABLED:
            raise ValueError(
                "⚠️  LIVE_TRADING_ENABLED is False in config_live.py\n"
                "Set LIVE_TRADING_ENABLED = True to enable live trading"
            )

        # Initialize base class
        super().__init__(config, silent=silent)

        # Initialize Hyperliquid connection
        try:
            self.hl = HyperliquidLive(env_file=config.ENV_FILE)
        except ConnectionError as e:
            print(f"\n{e}")
            print("\n🔧 TROUBLESHOOTING STEPS:")
            print("=" * 70)
            print("1. Check internet connection:  ping -c 3 8.8.8.8")
            print("2. Check DNS resolution:       ping -c 3 api.hyperliquid.xyz")
            print("3. Test API endpoint:          curl -v https://api.hyperliquid.xyz/info")
            print("4. Check VPN/proxy settings")
            print("5. Try: sudo systemctl restart NetworkManager")
            print("=" * 70)
            raise
        except ValueError:
            raise
        except Exception as e:
            print(f"\n❌ Unexpected error initializing Hyperliquid connection:")
            print(f"   {type(e).__name__}: {e}")
            raise

        # Get real account state
        account_info = self.hl.get_account_value()

        # Portfolio state (from real account)
        self.portfolio = {
            'balance': account_info['account_value'],
            'equity': account_info['account_value'],
            'margin_used': account_info['total_margin_used'],
            'unrealized_pnl': 0.0,
            'realized_pnl': 0.0
        }

        # Sync positions and portfolio with exchange
        if self.open_positions:
            self.sync_positions_with_exchange()

        # Starting balance for tracking
        self.starting_balance = account_info['account_value']
        self.daily_start_balance = account_info['account_value']
        self.max_daily_loss_usd = self.daily_start_balance * (config.MAX_DAILY_LOSS_PCT / 100)

        # Track SL verification cycle
        self.sl_verification_cycle_count = 0
        self.last_hyperliquid_sync = 0

        # Initialize Safety Monitor
        self.safety_monitor = None
        if getattr(config, 'SAFETY_MONITOR_ENABLED', True):
            from safety_monitor import SafetyMonitor
            self.safety_monitor = SafetyMonitor(self.hl, self.positions_lock, config.DATA_DIR)
            self.safety_monitor.start()

        if not silent:
            margin_info = f"${config.BASE_MARGIN_USD}×({config.MARGIN_MULTIPLIER_POOR}-{config.MARGIN_MULTIPLIER_EXCELLENT}x)"
            print(f"🌙 Live Engine | Balance: ${self.portfolio['balance']:,.2f} | Margin: {margin_info} | TP: {config.TAKE_PROFIT_PCT}% SL: {config.STOP_LOSS_PCT}% | Max Lev: {config.MAX_LEVERAGE}x | Loss Limit: ${self.max_daily_loss_usd:.2f}")

    # ─── Abstract method implementations ────────────────────────────────

    def _log_tag(self) -> str:
        return "LIVE"

    def _trade_id_prefix(self) -> str:
        return "trade"

    def _get_balance(self) -> float:
        return self.hl.get_account_value()['account_value']

    def get_current_price(self, coin: str) -> float:
        """Get current mid price from Hyperliquid."""
        try:
            ask, bid = self.hl.get_ask_bid(coin)
            if ask > 0 and bid > 0:
                return (ask + bid) / 2
            return 0.0
        except Exception:
            return 0.0

    # ─── Live order execution ───────────────────────────────────────────

    def _execute_open(self, signal: dict, position_data: dict) -> dict | None:
        """
        Execute a real trade on Hyperliquid.
        Returns dict with filled price, size, and order IDs, or None on failure.
        """
        coin = position_data['coin']
        direction = position_data['direction']
        leverage = position_data['leverage']
        size = position_data['size']

        # Get live market prices
        ask, bid = self.hl.get_ask_bid(coin)
        if ask <= 0 or bid <= 0 or bid >= ask:
            print(f"  ❌ Invalid prices for {coin}: ask=${ask}, bid=${bid}")
            return None

        # Use aggressive market order price
        if direction == "LONG":
            entry_price = ask * 1.001
        else:
            entry_price = bid * 0.999

        # Recalculate size from actual price
        position_value = position_data['margin_used'] * leverage
        size = position_value / entry_price

        if size <= 0:
            print(f"  ❌ Invalid position size: {size}")
            return None

        # Recalculate TP/SL from actual entry price
        tp_price, sl_price = self._calculate_tp_sl(entry_price, direction, leverage)

        # Place market order
        is_buy = (direction == "LONG")
        order_result = self.hl.place_market_order(
            coin=coin, is_buy=is_buy, size=size,
            leverage=leverage, stop_loss_pct=config.STOP_LOSS_PCT,
            skip_leverage_setting=False
        )

        if not order_result or order_result.get('status') != 'ok':
            print(f"  ❌ Order failed: {order_result}")
            return None

        # Extract fill info
        filled_price = entry_price
        filled_size = size
        if 'response' in order_result and 'data' in order_result['response']:
            data = order_result['response']['data']
            if 'statuses' in data and len(data['statuses']) > 0:
                status = data['statuses'][0]
                if 'filled' in status:
                    filled_info = status['filled']
                    filled_price = float(filled_info.get('avgPx', entry_price))
                    filled_size = float(filled_info.get('totalSz', size))

        position_order_id = order_result.get('position_order_id')
        sl_order_id = order_result.get('sl_order_id')

        # Verify position exists on exchange. Distinguish a genuine "not filled"
        # (snapshot succeeded, no position) from a transient read error (429):
        # on a read error we TRUST the already-'ok' order result rather than
        # abort and orphan a position that may well have filled. get_position
        # now RAISES on API error instead of returning None, so the two cases
        # are separable here.
        time.sleep(0.5)
        try:
            exchange_pos = self.hl.get_position(coin)
            verify_errored = False
        except Exception as e:
            print(f"  ⚠️  Could not verify {coin} fill ({e}) - trusting order result")
            exchange_pos = None
            verify_errored = True

        if not exchange_pos and not verify_errored:
            print(f"  ⚠️  Position not found on exchange - may not have filled")
            return None

        if exchange_pos:
            filled_price = exchange_pos.get('entry_price', filled_price)
            filled_size = exchange_pos.get('size', filled_size)

        # Hard SL price for safety monitor
        hard_sl_pct = getattr(config, 'SAFETY_HARD_SL_PCT', 1.5)
        if direction == "LONG":
            hard_sl_price = filled_price * (1 - hard_sl_pct / 100)
        else:
            hard_sl_price = filled_price * (1 + hard_sl_pct / 100)

        return {
            'entry_price': filled_price,
            'size': filled_size,
            'exchange_filled_price': filled_price,
            'exchange_filled_size': filled_size,
            'tp_price': tp_price,
            'sl_price': sl_price,
            'original_sl_price': sl_price,
            'position_order_id': position_order_id,
            'sl_order_id': sl_order_id if sl_order_id else '',
            'hard_sl_price': hard_sl_price,
            'sl_verified_at': datetime.now().isoformat() if sl_order_id else '',
            'sl_verification_count': 1 if sl_order_id else 0
        }

    def _execute_close(self, position_id: str, position: dict, exit_price: float, exit_reason: str) -> bool:
        """Execute a real close order on Hyperliquid.

        Returns True only when the exchange confirms the position is flat after
        the attempt; False if it is still open. We verify against the exchange
        rather than trusting the order result so a failed or phantom close can't
        orphan a still-open position (the bot booking it as closed and dropping
        it from tracking is what left positions open on-exchange but untracked).
        """
        coin = position['coin']
        size = position['size']
        is_long = (position['direction'] == "LONG")

        order_result = self.hl.close_position(coin=coin, size=size, is_long=is_long)

        if not order_result or order_result.get('status') != 'ok':
            print(f"  ⚠️ Close order may have failed: {order_result}")

        # Confirm the position is actually flat before allowing finalization.
        try:
            still_open = self.hl.get_position(coin)
        except Exception as e:
            # Verification failed — be conservative and keep the position
            # tracked; the next cycle re-verifies (self-heals on API recovery).
            print(f"  ⚠️ Could not verify close for {coin} ({e}) - keeping tracked")
            return False

        if still_open:
            print(f"  ❌ {coin} still open on exchange after close attempt "
                  f"(size {still_open.get('size')}) - keeping tracked for retry")
            return False
        return True

    def _update_portfolio_on_close(self, pnl: float, margin_used: float):
        """Live engine: only track realized_pnl, balance synced from exchange."""
        self.portfolio['realized_pnl'] += pnl

    # ─── Exchange sync ──────────────────────────────────────────────────

    def sync_positions_with_exchange(self):
        """Reconcile local positions against ONE exchange snapshot per cycle.

        Fetches user_state once (positions + account value) instead of one
        `get_position` call per position plus a separate account-value fetch —
        collapsing ~N+ identical clearinghouseState requests/cycle down to one,
        which is what was driving the 429 storm.

        On snapshot failure (e.g. 429) we KEEP every position tracked and skip
        the cycle. A failed read must never be mistaken for "position closed":
        that is exactly what booked phantom $0 closes and double-counted PnL.
        A position is closed here ONLY when a *successful* snapshot shows it
        absent. See HyperliquidLive.get_user_state / parse_position.
        """
        try:
            user_state = self.hl.get_user_state()
        except Exception as e:
            print(f"  ⚠️ Position sync skipped — exchange snapshot failed ({e}); "
                  f"positions kept tracked, retrying next cycle")
            return

        total_unrealized_pnl = 0.0

        with self.positions_lock:
            positions_snapshot = list(self.open_positions.items())

        for pos_id, local_pos in positions_snapshot:
            coin = local_pos['coin']
            exchange_pos = self.hl.parse_position(user_state, coin)

            if not exchange_pos:
                # Authoritative: the snapshot succeeded and the coin is absent,
                # so the position really did close externally.
                print(f"  ⚠️ {coin} closed externally")
                self.event_logger.log_external_closure(pos_id, coin)
                try:
                    ask, bid = self.hl.get_ask_bid(coin)
                    exit_price = (ask + bid) / 2
                except Exception:
                    exit_price = 0
                # Fall back to entry price (PnL ~0) rather than a bogus 0 mark,
                # which would book +/- full notional in close_position().
                if not exit_price or exit_price <= 0:
                    exit_price = local_pos.get('entry_price', 0)
                self.close_position(pos_id, exit_price, "Wallet Closed Position")
            else:
                new_pnl = exchange_pos['unrealized_pnl']
                with self.positions_lock:
                    local_pos['unrealized_pnl'] = new_pnl
                total_unrealized_pnl += new_pnl

        self.portfolio['unrealized_pnl'] = total_unrealized_pnl
        # Account value from the SAME snapshot — no extra API call.
        self._apply_account_value(self.hl.parse_account_value(user_state))

    def _apply_account_value(self, account_info: dict):
        """Write balance/margin/equity from a parsed account_value dict.

        Refuses to overwrite a known-good balance with the all-zeros error
        sentinel from get_account_value (a failed read must not zero the books).
        """
        bal = account_info.get('account_value', 0.0)
        if not bal or bal <= 0:
            return
        self.portfolio['balance'] = bal
        self.portfolio['margin_used'] = account_info.get('total_margin_used', 0.0)
        self.portfolio['equity'] = bal + self.portfolio.get('unrealized_pnl', 0.0)

    def sync_portfolio_with_exchange(self):
        """Sync portfolio from a fresh account-value fetch (standalone callers).

        The hot per-cycle path uses _apply_account_value with the shared
        snapshot from sync_positions_with_exchange instead, to avoid a second
        clearinghouseState request.
        """
        try:
            self._apply_account_value(self.hl.get_account_value())
        except Exception as e:
            print(f"⚠️  Error syncing portfolio: {e}")

    def verify_all_stop_loss_orders(self):
        """Health check: Verify all open positions have active SL orders."""
        if not getattr(config, 'VERIFY_SL_ORDERS', True):
            return

        with self.positions_lock:
            positions_snapshot = list(self.open_positions.items())

        for pos_id, position in positions_snapshot:
            coin = position['coin']
            sl_order_id = position.get('sl_order_id', '')

            if not sl_order_id:
                print(f"  ⚠️  {coin}: No SL order ID - position was opened without SL!")
                continue

            verified = self.hl.verify_stop_loss_order(coin, sl_order_id)

            if verified:
                with self.positions_lock:
                    if pos_id in self.open_positions:
                        self.open_positions[pos_id]['sl_verified_at'] = datetime.now().isoformat()
                        self.open_positions[pos_id]['sl_verification_count'] = position.get('sl_verification_count', 0) + 1
            else:
                # SL missing - try to re-place
                print(f"  ❌ CRITICAL: {coin} SL order missing! Attempting to re-place...")
                direction = position['direction']
                size = position['size']
                sl_price = position['original_sl_price']
                is_long = (direction == "LONG")

                sl_result = self.hl.place_stop_loss_order(coin, size, sl_price, is_long)

                if sl_result and sl_result.get('status') == 'ok':
                    print(f"  ✅ {coin}: SL order re-placed successfully")
                    with self.positions_lock:
                        if pos_id in self.open_positions:
                            response_data = sl_result.get('response', {}).get('data', {})
                            statuses = response_data.get('statuses', [])
                            if statuses:
                                new_sl_id = statuses[0].get('oid')
                                self.open_positions[pos_id]['sl_order_id'] = new_sl_id
                                self.open_positions[pos_id]['sl_verified_at'] = datetime.now().isoformat()
                else:
                    # Can't place SL - close for safety
                    print(f"  ❌ {coin}: Cannot place SL - closing position for safety!")
                    ask, bid = self.hl.get_ask_bid(coin)
                    current_price = (ask + bid) / 2
                    self.close_position(pos_id, current_price, "SL Missing - Safety Close")

    # ─── Live-specific close with actual PnL ────────────────────────────

    def close_position_with_pnl(self, position_id: str, realized_pnl: float, exit_reason: str):
        """
        Close a position using the actual realized PnL from Hyperliquid.
        Used for external closes where we don't have accurate exit price.
        """
        if position_id not in self.open_positions:
            print(f"  ⚠️ Position {position_id} not found")
            return

        position = self.open_positions[position_id]
        coin = position['coin']
        direction = position['direction']
        size = position['size']
        leverage = position['leverage']
        entry_price = position['entry_price']
        margin_used = position['margin_used']

        print(f"  🔴 Closing {coin} {direction} {size:.4f} - {exit_reason}")

        # Reverse-engineer exit price from PnL
        if leverage > 0 and margin_used > 0:
            price_change_pct = realized_pnl / (leverage * margin_used)
            if direction == "LONG":
                exit_price = entry_price * (1 + price_change_pct)
            else:
                exit_price = entry_price * (1 - price_change_pct)
        else:
            exit_price = entry_price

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
            'entry_price': entry_price,
            'exit_price': exit_price,
            'margin_used': margin_used,
            'pnl': realized_pnl,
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

        # Update position status
        position['status'] = 'closed'
        df_pos = pd.read_csv(self.positions_file)
        df_pos.loc[df_pos['position_id'] == position_id, 'status'] = 'closed'
        df_pos.to_csv(self.positions_file, index=False)

        # Remove from open positions
        with self.positions_lock:
            del self.open_positions[position_id]

        # Update portfolio
        self.portfolio['realized_pnl'] += realized_pnl

        # Update trader stats
        if config.ENABLE_TRADER_FILTERING:
            self._update_trader_stats(position['wallet_address'], realized_pnl)

        # Log event
        pnl_pct = (realized_pnl / margin_used) * 100 if margin_used > 0 else 0
        self.event_logger.log_position_closed(
            coin, direction, realized_pnl, pnl_pct, exit_reason, position['wallet_address']
        )

        pnl_emoji = "💰" if realized_pnl > 0 else "💸"
        print(f"     {pnl_emoji} ${realized_pnl:+.2f} ({pnl_pct:+.1f}%)")

    # ─── Position update (with exchange sync) ───────────────────────────

    def update_positions(self):
        """Update all open positions - sync with exchange, check TP/SL."""
        # Sync with exchange first
        self.sync_positions_with_exchange()

        # Sync Hyperliquid trade history (periodic)
        self.sync_hyperliquid_history()

        # Verify SL orders periodically
        self.sl_verification_cycle_count += 1
        verification_interval_cycles = getattr(config, 'SL_VERIFICATION_INTERVAL', 300) // getattr(config, 'CHECK_INTERVAL_SECONDS', 3)

        if self.sl_verification_cycle_count >= verification_interval_cycles:
            if len(self.open_positions) > 0:
                print(f"  🔍 Verifying SL orders for {len(self.open_positions)} position(s)...")
                self.verify_all_stop_loss_orders()
            self.sl_verification_cycle_count = 0

        positions_to_close = []
        total_positions = len(self.open_positions)

        # Phase 3 (opt-in): fetch every mid price in ONE call instead of one
        # get_ask_bid() per position. OFF by default — changing the price source
        # for live TP/SL needs a supervised run to verify. Empty dict (disabled or
        # error) -> per-coin get_ask_bid fallback below, so behavior is unchanged.
        all_mids = {}
        if getattr(config, 'BATCH_POSITION_PRICES', False) and total_positions > 0:
            all_mids = self.hl.get_all_mids()

        for idx, (pos_id, position) in enumerate(self.open_positions.items(), 1):
            print(f"\r      Position {idx:03d} of {total_positions:03d}...", end="", flush=True)

            coin = position['coin']
            direction = position['direction']
            entry_price = position['entry_price']
            tp_price = position['tp_price']
            sl_price = position['sl_price']

            # Use the batched mid when available; otherwise fall back to the
            # authoritative per-coin ask/bid. current_price == mid either way.
            mid = all_mids.get(coin)
            if mid is not None and mid > 0:
                ask = bid = current_price = mid
            else:
                ask, bid = self.hl.get_ask_bid(coin)
                current_price = (ask + bid) / 2

            # Guard against bad price feed: a 0/negative mark (transient API
            # failure or illiquid coin) would be <= sl_price for every LONG and
            # <= tp_price for every SHORT, tripping a phantom SL/TP close at
            # exit_price=0 that books +/- full notional. Skip this position for
            # the cycle instead.
            if not (ask and bid) or current_price <= 0:
                print(f"\r      ⚠️ {coin}: invalid price feed (ask={ask}, bid={bid}) - skipping TP/SL check")
                continue

            # Check TP/SL with trailing
            if direction == "LONG":
                if current_price > position.get('highest_price', entry_price):
                    position['highest_price'] = current_price
                    if config.ENABLE_TRAILING_SL:
                        price_gain_pct = ((current_price - entry_price) / entry_price) * 100
                        if price_gain_pct >= config.TRAILING_SL_TRIGGER_PCT:
                            new_sl = entry_price * (1 + (price_gain_pct - config.TRAILING_SL_STEP_PCT) / 100)
                            if new_sl > position['sl_price']:
                                position['sl_price'] = new_sl

                if current_price >= tp_price:
                    positions_to_close.append((pos_id, current_price, "TP Hit"))
                elif current_price <= sl_price:
                    positions_to_close.append((pos_id, current_price, "SL Hit"))

            else:  # SHORT
                if current_price < position.get('lowest_price', entry_price):
                    position['lowest_price'] = current_price
                    if config.ENABLE_TRAILING_SL:
                        price_gain_pct = ((entry_price - current_price) / entry_price) * 100
                        if price_gain_pct >= config.TRAILING_SL_TRIGGER_PCT:
                            new_sl = entry_price * (1 - (price_gain_pct - config.TRAILING_SL_STEP_PCT) / 100)
                            if new_sl < position['sl_price']:
                                position['sl_price'] = new_sl

                if current_price <= tp_price:
                    positions_to_close.append((pos_id, current_price, "TP Hit"))
                elif current_price >= sl_price:
                    positions_to_close.append((pos_id, current_price, "SL Hit"))

            position['current_price'] = current_price

        if total_positions > 0:
            print(f"\r      ✅ Updated {total_positions} position(s)      ")

        for pos_id, price, reason in positions_to_close:
            self.close_position(pos_id, price, reason)

    # ─── Live-specific trader stats (with advanced metrics) ──────────────

    def _update_trader_stats(self, wallet_address: str, pnl: float):
        """Update trader performance with advanced risk metrics."""
        trades_df = pd.read_csv(self.trades_file)
        wallet_trades = trades_df[trades_df['wallet_address'] == wallet_address]

        stats = self._build_stats_dict(wallet_address, wallet_trades)

        if len(wallet_trades) > 0:
            advanced_metrics = self._calculate_advanced_metrics(wallet_address)
            stats.update({
                'max_drawdown_pct': advanced_metrics['max_drawdown_pct'],
                'avg_drawdown_pct': advanced_metrics['avg_drawdown_pct'],
                'sharpe_ratio': advanced_metrics['sharpe_ratio'],
                'avg_trade_duration_hours': advanced_metrics['avg_trade_duration_hours'],
                'wallet_age_days': advanced_metrics['wallet_age_days']
            })

        self.trader_stats[wallet_address] = stats

        # Check blocking (live uses stricter rule: consecutive losses AND more losses than wins)
        has_consecutive_losses = stats['consecutive_losses'] >= config.STOP_IF_CONSECUTIVE_LOSSES
        has_more_losses = stats['losing_trades'] > stats['winning_trades']

        if has_consecutive_losses and has_more_losses and not stats['is_blocked']:
            stats['is_blocked'] = True
            self.blocked_traders.add(wallet_address)
            print(f"  ⛔ Trader {wallet_address[:10]}... blocked ({stats['consecutive_losses']} losses, {stats['losing_trades']}L/{stats['winning_trades']}W)")
            self.event_logger.log_trader_blocked(
                wallet_address,
                f"{stats['consecutive_losses']} consecutive losses AND {stats['losing_trades']}L > {stats['winning_trades']}W",
                {'consecutive_losses': stats['consecutive_losses'],
                 'winning_trades': stats['winning_trades'],
                 'losing_trades': stats['losing_trades']}
            )

        # Save to JSON database
        self._save_stats_to_json(wallet_address, stats)

    # ─── Advanced metrics (live-only) ───────────────────────────────────

    def _calculate_advanced_metrics(self, wallet_address: str) -> dict:
        """Calculate advanced risk metrics: drawdown, sharpe, duration, age."""
        trades_file = config.DATA_DIR / "live_trades.csv"
        wallet_age_from_metadata = self._get_wallet_age_from_metadata(wallet_address)

        default_return = {
            'max_drawdown_pct': 0.0, 'avg_drawdown_pct': 0.0,
            'sharpe_ratio': 0.0, 'avg_trade_duration_hours': 0.0,
            'wallet_age_days': wallet_age_from_metadata or 0
        }

        try:
            if not trades_file.exists():
                return default_return

            df = pd.read_csv(trades_file)
            df['closed_at'] = pd.to_datetime(df['closed_at'])
            if 'opened_at' in df.columns:
                df['opened_at'] = pd.to_datetime(df['opened_at'])

            wallet_trades = df[df['wallet_address'] == wallet_address].copy()
            if wallet_trades.empty:
                return default_return

            wallet_trades = wallet_trades.sort_values('closed_at')

            # Drawdown
            wallet_trades['cumulative_pnl'] = wallet_trades['pnl'].cumsum()
            wallet_trades['running_max'] = wallet_trades['cumulative_pnl'].expanding().max()
            wallet_trades['drawdown'] = wallet_trades['running_max'] - wallet_trades['cumulative_pnl']
            wallet_trades['drawdown_pct'] = wallet_trades.apply(
                lambda row: (row['drawdown'] / abs(row['running_max']) * 100) if row['running_max'] > 0 else 0.0,
                axis=1
            )

            max_drawdown_pct = wallet_trades['drawdown_pct'].max()
            avg_drawdown_pct = wallet_trades.tail(100)['drawdown_pct'].mean()

            # Sharpe ratio
            returns = wallet_trades['pnl'].values
            if len(returns) > 1:
                mean_return = returns.mean()
                std_return = returns.std()
                sharpe_ratio = (mean_return * (360 ** 0.5) / std_return) if std_return > 0 else 0.0
            else:
                sharpe_ratio = 0.0

            # Average trade duration
            if 'duration_seconds' in wallet_trades.columns:
                avg_trade_duration_hours = wallet_trades['duration_seconds'].mean() / 3600
            else:
                avg_trade_duration_hours = 0.0

            # Wallet age
            if wallet_age_from_metadata:
                wallet_age_days = wallet_age_from_metadata
            elif 'opened_at' in wallet_trades.columns:
                wallet_age_days = (datetime.now() - wallet_trades['opened_at'].min()).days
            else:
                wallet_age_days = (datetime.now() - wallet_trades['closed_at'].min()).days

            return {
                'max_drawdown_pct': round(max_drawdown_pct, 2),
                'avg_drawdown_pct': round(avg_drawdown_pct, 2),
                'sharpe_ratio': round(sharpe_ratio, 2),
                'avg_trade_duration_hours': round(avg_trade_duration_hours, 2),
                'wallet_age_days': wallet_age_days
            }

        except Exception as e:
            print(f"⚠️  Warning: Could not calculate advanced metrics for {wallet_address[:10]}...: {e}")
            return default_return

    def _get_wallet_age_from_metadata(self, wallet_address: str) -> int:
        """Get wallet age from metadata (CMM data)."""
        try:
            wallets_file = config.DATA_DIR / "live_trading_wallets.json"
            if not wallets_file.exists():
                return 0
            with open(wallets_file, 'r') as f:
                data = json.load(f)
            wallets = data.get('wallets', {})
            if wallet_address not in wallets:
                return 0
            return wallets[wallet_address].get('metadata', {}).get('wallet_age_days', 0)
        except Exception:
            return 0

    def _save_stats_to_json(self, wallet_address: str, stats: dict):
        """Save trader stats to JSON database."""
        wallets_file = config.DATA_DIR / "live_trading_wallets.json"
        try:
            with open(wallets_file, 'r') as f:
                data = json.load(f)
            wallets = data.get('wallets', {})

            if wallet_address in wallets:
                total = stats['total_trades']
                win_rate = (stats['winning_trades'] / total * 100) if total > 0 else 0
                avg_pnl = stats['total_pnl'] / total if total > 0 else 0

                wallets[wallet_address]['performance_snapshot'] = {
                    'total_pnl': round(stats['total_pnl'], 2),
                    'total_trades': stats['total_trades'],
                    'winning_trades': stats['winning_trades'],
                    'losing_trades': stats['losing_trades'],
                    'wins': stats['winning_trades'],
                    'losses': stats['losing_trades'],
                    'win_rate': round(win_rate, 2),
                    'avg_pnl': round(avg_pnl, 2),
                    'consecutive_losses': stats['consecutive_losses'],
                    'total_wins_pnl': round(stats['total_wins_pnl'], 2),
                    'total_losses_pnl': round(stats['total_losses_pnl'], 2),
                    'is_blocked': stats['is_blocked'],
                    'last_updated': stats['last_updated'],
                    'max_drawdown_pct': stats.get('max_drawdown_pct', 0.0),
                    'avg_drawdown_pct': stats.get('avg_drawdown_pct', 0.0),
                    'sharpe_ratio': stats.get('sharpe_ratio', 0.0),
                    'avg_trade_duration_hours': stats.get('avg_trade_duration_hours', 0.0),
                    'wallet_age_days': stats.get('wallet_age_days', 0)
                }

                wallets[wallet_address]['metadata']['last_modified'] = datetime.now().isoformat()

                if 'change_history' not in wallets[wallet_address]:
                    wallets[wallet_address]['change_history'] = []
                wallets[wallet_address]['change_history'].append({
                    'timestamp': datetime.now().isoformat(),
                    'type': 'performance_update',
                    'details': f"Trade closed: PnL {stats['total_pnl']:.2f} ({stats['total_trades']} trades)"
                })
                if len(wallets[wallet_address]['change_history']) > 50:
                    wallets[wallet_address]['change_history'] = wallets[wallet_address]['change_history'][-50:]

                # Atomic write
                temp_file = wallets_file.with_suffix('.tmp')
                with open(temp_file, 'w') as f:
                    json.dump(data, f, indent=2)
                temp_file.replace(wallets_file)

        except Exception as e:
            print(f"⚠️  Warning: Could not update performance in JSON: {e}")

    # ─── Portfolio snapshot (live) ───────────────────────────────────────

    def save_portfolio_snapshot(self):
        """Save current portfolio state from real Hyperliquid data."""
        try:
            account_info = self.hl.get_account_value()
            snapshot = {
                'timestamp': datetime.now().isoformat(),
                'balance': account_info['account_value'],
                'equity': account_info['account_value'],
                'margin_used': account_info['total_margin_used'],
                'unrealized_pnl': self.portfolio.get('unrealized_pnl', 0.0),
                'realized_pnl': self.portfolio.get('realized_pnl', 0.0),
                'total_trades': len(self._get_trades_df_cached()),  # cached: snapshot runs every tick
                'open_positions': len(self.open_positions),
                'daily_pnl': self.daily_pnl
            }
            df = pd.DataFrame([snapshot])
            df.to_csv(self.portfolio_file, mode='a', header=False, index=False)
        except Exception as e:
            print(f"⚠️  Error saving portfolio snapshot: {e}")

    # ─── Hyperliquid history sync ───────────────────────────────────────

    def sync_hyperliquid_history(self):
        """Sync trade history from Hyperliquid API."""
        current_time = time.time()
        if current_time - self.last_hyperliquid_sync < config.HYPERLIQUID_SYNC_INTERVAL:
            return

        try:
            from datetime import timedelta
            since_timestamp = datetime.now() - timedelta(days=config.HYPERLIQUID_HISTORY_DAYS)

            fills = self.hl.info.user_fills(self.hl.vault_address)
            if not fills:
                self.last_hyperliquid_sync = current_time
                return

            trades = []
            for fill in fills:
                timestamp_ms = fill.get('time', 0)
                timestamp = datetime.fromtimestamp(timestamp_ms / 1000.0)
                if timestamp < since_timestamp:
                    continue
                coin = fill.get('coin', 'UNKNOWN')
                price = float(fill.get('px', 0))
                size = float(fill.get('sz', 0))
                side = fill.get('side', '')
                fee = float(fill.get('fee', 0))
                closed_pnl = fill.get('closedPnl', None)
                is_closing = closed_pnl is not None
                pnl = float(closed_pnl) if closed_pnl else 0.0

                trades.append({
                    'timestamp': timestamp,
                    'coin': coin,
                    'side': "BUY" if side == "B" else "SELL",
                    'price': price,
                    'size': size,
                    'fee': fee,
                    'is_closing': is_closing,
                    'pnl': pnl,
                    'timestamp_ms': timestamp_ms
                })

            if trades:
                df = pd.DataFrame(trades)
                df = df.sort_values('timestamp', ascending=False)
                df.to_csv(config.HYPERLIQUID_HISTORY_FILE, index=False)

            self.last_hyperliquid_sync = current_time

        except Exception as e:
            print(f"  ⚠️ Hyperliquid history sync failed: {e}")


if __name__ == "__main__":
    print("Live Trading Engine - use run_live_bot.py to start trading")
