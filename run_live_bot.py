#!/usr/bin/env python3
"""
🌙 Apexliquid Copy Trading System
Live trading mode - executes real trades with real money

Integrates:
1. Wallet Monitoring (poll every 15s)
2. Signal Detection (BUY/SELL signals)
3. Live Trading Engine (real money execution)
4. Enhanced reporting with wallet links and orphan detection
"""

import time
import json
import os
import sys
import argparse
import pandas as pd
from datetime import datetime
from pathlib import Path
from monitor_wallets_live import WalletMonitorLive
from live_trading_engine import LiveTradingEngine
import config_live as config
from display_utils import print_portfolio_table, print_running_statistics
from bot_status_tracker import BotStatusTracker

class LiveCopyTradingSystem:
    """Main LIVE copy trading system - EXECUTES REAL TRADES"""

    def __init__(self):
        # SAFETY CHECK
        if not config.LIVE_TRADING_ENABLED:
            print("_" * 80)
            print("🛑 LIVE TRADING IS DISABLED")
            print("_" * 80)
            print("Set LIVE_TRADING_ENABLED = True in config_live.py to enable")
            print("_" * 80)
            raise SystemExit(1)

        # Check for environment variable bypass
        if os.getenv('MOONDEV_LIVE_CONFIRMED') != 'true':
            print("\n⚠️  WARNING: This executes REAL trades with REAL money")
            print("Type 'YES' to confirm: ", end="")
            confirmation = input().strip().upper()
            if confirmation != "YES":
                print("❌ Cancelled")
                raise SystemExit(1)

        # Initialize engine (will throw error if env vars not set)
        try:
            self.engine = LiveTradingEngine(silent=True)
        except Exception as e:
            print(f"\n❌ Init failed: {str(e)}")
            print("Check: 1) HYPER_LIQUID_ETH_PRIVATE_KEY in .env 2) Account balance")
            print("  3. Hyperliquid API is accessible")
            raise SystemExit(1)

        # Initialize LIVE monitor with live wallet file
        self.monitor = WalletMonitorLive(wallets_file=str(config.LIVE_WALLETS_FILE))
        self.signals_file = Path("data/live_wallet_signals.csv")
        
        # Initialize last_processed_signal to current count (avoid processing historical signals)
        if self.signals_file.exists():
            df_signals = pd.read_csv(self.signals_file)
            self.last_processed_signal = len(df_signals)  # Start from current end
        else:
            self.last_processed_signal = 0

        # Load wallet tracking data
        self.load_wallet_data()
        
        # Periodic reload timer for blocked traders
        self.last_reload_time = time.time()
        self.reload_interval = 300  # 5 minutes
        
        # Periodic reload timer for wallets
        self.last_wallet_reload_time = time.time()
        self.wallet_reload_interval = 300  # 5 minutes

        # Count disabled wallets for summary
        disabled_count = 0
        if config.LIVE_WALLETS_FILE.exists():
            with open(config.LIVE_WALLETS_FILE, 'r') as f:
                wallets_data = json.load(f)
                disabled_wallets_list = wallets_data.get('disabled_wallets', [])
                disabled_count = len(disabled_wallets_list)

        # Initialize status tracker
        self.status_tracker = BotStatusTracker()
        self.status_tracker.set_state('initializing')
        
        # Track bot start time
        bot_start_time = datetime.now().isoformat()
        
        self.status_tracker.update(
            mode=config.TRADE_MODE,
            balance=self.engine.portfolio['balance'],
            open_positions=len(self.engine.open_positions),
            bot_start_time=bot_start_time
        )

        # Simplified startup message
        margin_str = f"${config.BASE_MARGIN_USD}×({config.MARGIN_MULTIPLIER_POOR}-{config.MARGIN_MULTIPLIER_EXCELLENT}x)"
        wallet_str = f"{len(self.monitor.wallets)}" + (f" (-{disabled_count})" if disabled_count > 0 else "")
        
        print(f"\n{'='*80}")
        print("🌙 LIVE COPY TRADING SYSTEM")
        print(f"{'='*80}")
        print(f"Mode: {config.TRADE_MODE} | Balance: ${self.engine.portfolio['balance']:,.2f} | Wallets: {wallet_str}")
        print(f"Margin: {margin_str} | TP/SL: {config.TAKE_PROFIT_PCT}%/{config.STOP_LOSS_PCT}% | Max Lev: {config.MAX_LEVERAGE}x")
        print(f"Poll: {config.CHECK_INTERVAL_SECONDS}s | Loss Limit: ${config.MAX_DAILY_LOSS_USD:.2f}")
        print(f"{'='*80}\n")

    def load_wallet_data(self):
        """Load wallet tracking data to detect orphaned positions"""
        from wallet_database_helpers import load_active_wallets, load_disabled_wallets
        
        wallets_file = str(config.LIVE_WALLETS_FILE)
        
        # Use helper functions that support both old and new formats
        active_wallets_list = load_active_wallets(wallets_file)
        disabled_wallets_list = load_disabled_wallets(wallets_file)
        
        self.active_wallets = set(active_wallets_list)
        self.disabled_wallets = set([w['address'] if isinstance(w, dict) else w for w in disabled_wallets_list])

    def create_wallet_link(self, wallet_address):
        """Create clickable terminal link for wallet"""
        short = f"apex-{wallet_address[2:7]}"
        url = f"https://apexliquid.bot/detail?address={wallet_address}"
        return f"\033]8;;{url}\033\\{short}\033]8;;\033\\"

    def get_orphan_icon(self, wallet_address):
        """Get orphan status icon for a wallet"""
        if wallet_address in self.active_wallets:
            return ""
        elif wallet_address in self.disabled_wallets:
            return " ⛔"
        else:
            return " 🪦"
    
    def reload_blocked_traders(self):
        """
        Reload blocked traders from blocked_traders.json
        Updates the engine's blocked_traders set without restart
        """
        import json
        from pathlib import Path
        
        blocked_file = Path("data/blocked_traders.json")
        
        if not blocked_file.exists():
            return
        
        try:
            with open(blocked_file, 'r') as f:
                blocked_data = json.load(f)
            
            # Get new blocked list
            new_blocked = set(blocked_data.get('blocked_wallets', []))
            
            # Check if changed
            if new_blocked != self.engine.blocked_traders:
                old_count = len(self.engine.blocked_traders)
                self.engine.blocked_traders = new_blocked
                new_count = len(self.engine.blocked_traders)
                
                print(f"\n🔄 Reloaded blocked traders: {new_count} total")
                
                if new_count > old_count:
                    print(f"   ➕ Added {new_count - old_count} new blocks")
                elif new_count < old_count:
                    print(f"   ➖ Removed {old_count - new_count} blocks")
                    
        except Exception as e:
            print(f"⚠️  Error reloading blocked traders: {e}")
    
    def reload_wallets(self):
        """
        Reload wallet list from wallets file
        Updates the monitor's wallet list and active/disabled sets without restart
        Also reloads premium wallets configuration
        """
        from wallet_database_helpers import load_premium_wallets
        
        try:
            old_wallet_count = len(self.monitor.wallets)
            
            # Reload wallets in the monitor
            wallets_file = str(config.LIVE_WALLETS_FILE)
            self.monitor.wallets = self.monitor.load_wallets(wallets_file)
            
            # Reload wallet tracking data
            self.load_wallet_data()
            
            new_wallet_count = len(self.monitor.wallets)
            
            if new_wallet_count != old_wallet_count:
                print(f"\n🔄 Reloaded wallet list: {new_wallet_count} total")
                
                if new_wallet_count > old_wallet_count:
                    print(f"   ➕ Added {new_wallet_count - old_wallet_count} new wallets")
                elif new_wallet_count < old_wallet_count:
                    print(f"   ➖ Removed {old_wallet_count - new_wallet_count} wallets")
                
                active_count = len(self.active_wallets)
                disabled_count = len(self.disabled_wallets)
                print(f"   📊 Status: {active_count} active, {disabled_count} disabled")
            
            # Reload premium wallets using helper function (supports both old and new formats)
            wallets_config_file = str(config.DATA_DIR / "live_trading_wallets.json")
            new_premium = load_premium_wallets(wallets_config_file)
            
            if new_premium != self.engine.premium_wallets:
                self.engine.premium_wallets = new_premium
                print(f"  ✨ Updated premium wallets: {len(new_premium)} wallets with custom margins")
                    
        except Exception as e:
            print(f"⚠️  Error reloading wallets: {e}")

    def process_new_signals(self):
        """Process any new signals that have been detected"""
        if not self.signals_file.exists():
            print("No signals detected")
            return []

        df_signals = pd.read_csv(self.signals_file)
        new_signals = df_signals.iloc[self.last_processed_signal:]

        if len(new_signals) == 0:
            print("No new signals")
            return []

        actually_processed = []
        
        for idx, signal in new_signals.iterrows():
            signal_dict = signal.to_dict()
            
            # Track positions opened before processing
            positions_before = len(self.engine.open_positions)
            
            # Process the signal
            self.engine.process_signal(signal_dict)
            
            # Check if a position was actually opened
            positions_after = len(self.engine.open_positions)
            if positions_after > positions_before:
                # A position was opened - track it for display
                actually_processed.append({
                    'coin': signal_dict['coin'],
                    'direction': signal_dict['direction'],
                    'leverage': signal_dict.get('leverage', 0),
                    'type': signal_dict['signal_type']
                })

            # Small delay between signals to avoid rate limiting
            if idx < len(new_signals) - 1:  # Don't delay after last signal
                time.sleep(0.5)

        self.last_processed_signal = len(df_signals)
        
        if actually_processed:
            print(f"🔔 {len(actually_processed)} position(s) opened")
        
        return actually_processed

    def update_open_positions(self):
        """Update all open positions and check TP/SL"""
        if len(self.engine.open_positions) > 0:
            self.engine.update_positions()
        else:
            print("No open positions")

    def print_summary(self):
        """Print current system summary"""
        self.load_wallet_data()

        # Sync portfolio state from Hyperliquid (balance, margin, equity)
        self.engine.sync_portfolio_with_exchange()

        # Use synced portfolio data
        balance = self.engine.portfolio['balance']
        margin_used = self.engine.portfolio['margin_used']
        equity = self.engine.portfolio['equity']
        realized_pnl = self.engine.portfolio['realized_pnl']
        unrealized_pnl = self.engine.portfolio.get('unrealized_pnl', 0.0)
        open_positions = len(self.engine.open_positions)

        # Portfolio display
        realized_color = "🟢" if realized_pnl >= 0 else "🔴"
        unrealized_color = "🟢" if unrealized_pnl >= 0 else "🔴"

        # Get REAL P&L from Hyperliquid export (priority) or fallback to CSV
        from display_utils import get_hyperliquid_real_pnl
        
        real_stats = get_hyperliquid_real_pnl()
        if real_stats:
            # Use real Hyperliquid P&L
            true_realized_pnl = real_stats['cumulative_pnl']
            pnl_source = "Hyperliquid"
        else:
            # Fallback to CSV (may be incorrect from direction mismatch bug)
            true_realized_pnl = 0.0
            if self.engine.trades_file.exists():
                try:
                    # Cached read (Phase 2.2): the trades CSV is read once per tick
                    # and reused for stats + running-statistics below.
                    df_trades = self.engine._get_trades_df_cached()
                    if not df_trades.empty:
                        true_realized_pnl = df_trades['pnl'].sum()
                except Exception as e:
                    print(f"⚠️ Error calculating total P&L: {e}")
            pnl_source = "CSV (may be inaccurate)"
        
        # Daily P&L
        daily_pnl = self.engine.daily_pnl
        daily_color = "🟢" if daily_pnl >= 0 else "🔴"

        # Get open positions summary by coin
        positions_summary = ""
        if open_positions > 0:
            coins_list = []
            for pos_id, pos in self.engine.open_positions.items():
                direction_emoji = "�" if pos['direction'] == "LONG" else "�"
                coins_list.append(f"{direction_emoji}{pos['coin']}")
            positions_summary = ", ".join(coins_list)
        else:
            positions_summary = "None"

        # Portfolio Table
        print("\n" + "_" * 100)
        print("""
 ██████   ██████  ██████  ████████ ███████  ██████  ██      ██  ██████  
 ██   ██ ██    ██ ██   ██    ██    ██      ██    ██ ██      ██ ██    ██ 
 ██████  ██    ██ ██████     ██    █████   ██    ██ ██      ██ ██    ██ 
 ██      ██    ██ ██   ██    ██    ██      ██    ██ ██      ██ ██    ██ 
 ██       ██████  ██   ██    ██    ██       ██████  ███████ ██  ██████  
        """)
        print("_" * 100)
        
        # Calculate total P&L (TRUE realized from CSV + unrealized)
        total_pnl = true_realized_pnl + unrealized_pnl
        total_color = "🟢" if total_pnl >= 0 else "🔴"
        
        # Purple ANSI color code
        PURPLE = '\033[95m'
        BOLD = '\033[1m'
        RESET = '\033[0m'
        
        # Format the P&L number
        sign = "+" if total_pnl >= 0 else "-"
        pnl_formatted = f"{sign}${abs(total_pnl):,.2f}"
        
        # Display total P&L in purple
        print(f"\n{PURPLE}{BOLD}TOTAL P&L (ALL TIME): {total_color} {pnl_formatted}{RESET}")
        if pnl_source != "Hyperliquid":
            print(f"{PURPLE}⚠️  Using {pnl_source} - Export Hyperliquid trades for accurate P&L{RESET}\n")
        else:
            print()  # Just newline if using Hyperliquid data
        
        print(f"{'Account':<25} {'Value':<20} {'P&L':<25} {'Value':<20}")
        print("-" * 100)
        pnl_label = f"{realized_color} Realized P&L ({pnl_source})"
        print(f"{'Balance':<25} ${balance:<19,.2f} {pnl_label:<34} ${true_realized_pnl:>19,.2f}")
        print(f"{'Equity':<25} ${equity:<19,.2f} {unrealized_color + ' Unrealized P&L':<25} ${unrealized_pnl:>19,.2f}")
        print(f"{'Margin Used':<25} ${margin_used:<19,.2f} {daily_color + ' Daily P&L':<25} ${daily_pnl:>19,.2f}")
        print(f"{'Open Positions':<25} {open_positions:<20}")
        if open_positions > 0:
            print("-" * 100)
            print(f"{'Positions:':<25} {positions_summary:<75}")
        print("_" * 100)
        
        # Show running statistics (removed misleading time-based stats).
        # Pass the cached frame so it isn't re-read from disk this tick.
        print_running_statistics(self.engine.trades_file, df_trades=self.engine._get_trades_df_cached())

        # Show open positions
        if len(self.engine.open_positions) > 0:
            open_positions = len(self.engine.open_positions)
            print(f"\n📈 OPEN POSITIONS ({open_positions}) - LIVE")
            for pos_id, pos in self.engine.open_positions.items():
                # Get current market price from exchange
                coin = pos['coin']
                try:
                    ask, bid = self.engine.hl.get_ask_bid(coin)
                    current_price = (ask + bid) / 2
                except Exception as e:
                    # Fallback to entry price if API fails
                    print(f"  ⚠️ Failed to get live price for {coin}: {e}")
                    current_price = pos['entry_price']
                
                unrealized = pos.get('unrealized_pnl', 0.0)
                unrealized_pct = (unrealized / pos['margin_used']) * 100 if pos['margin_used'] > 0 else 0

                pnl_emoji = "🟢" if unrealized >= 0 else "🔴"

                # Check trailing SL
                trailing_icon = ""
                if config.ENABLE_TRAILING_SL:
                    entry_price = pos['entry_price']
                    direction = pos['direction']

                    if direction == "LONG":
                        highest_price = pos.get('highest_price', entry_price)
                        price_gain_pct = ((highest_price - entry_price) / entry_price) * 100
                        if price_gain_pct >= config.TRAILING_SL_TRIGGER_PCT:
                            trailing_icon = " 🔒"
                    else:
                        lowest_price = pos.get('lowest_price', entry_price)
                        price_gain_pct = ((entry_price - lowest_price) / entry_price) * 100
                        if price_gain_pct >= config.TRAILING_SL_TRIGGER_PCT:
                            trailing_icon = " 🔒"

                wallet = pos['wallet_address']
                wallet_link = self.create_wallet_link(wallet)
                orphan_icon = self.get_orphan_icon(wallet)

                lev_str = f"{int(pos['leverage'])}x"

                print(f"  {pnl_emoji} {pos['coin']:<6} {pos['direction']:<5}{trailing_icon} {wallet_link}{orphan_icon} - Lev: {lev_str:>3} | Marg: {pos['margin_used']:>6.2f} | Entry: {pos['entry_price']:>7.2f} | Current: {current_price:>7.2f} | TP: {pos['tp_price']:>7.2f} | SL: {pos['sl_price']:>7.2f} | PnL: {unrealized:>8.2f} ({unrealized_pct:>+7.2f}%)")

        # Trade statistics
        if self.engine.trades_file.exists():
            df_trades = self.engine._get_trades_df_cached()  # cached: reused within this tick
            if len(df_trades) > 0:
                total_trades = len(df_trades)
                winning_trades = len(df_trades[df_trades['pnl'] > 0])
                losing_trades = len(df_trades[df_trades['pnl'] < 0])
                win_rate = (winning_trades / total_trades) * 100 if total_trades > 0 else 0

                avg_win = df_trades[df_trades['pnl'] > 0]['pnl'].mean() if winning_trades > 0 else 0
                avg_loss = df_trades[df_trades['pnl'] < 0]['pnl'].mean() if losing_trades > 0 else 0

                print(f"\n📊 STATS (LIVE)")
                print(f"   Trades: {total_trades} ({winning_trades}W/{losing_trades}L) | Win Rate: {win_rate:.1f}% | Avg: +{avg_win:.2f} / {avg_loss:.2f}")

    


    def run(self):
        """Main loop"""
        iteration = 0

        try:
            while True:
                iteration += 1

                print(f"\n{'='*120}")
                print(f"⚠️  Iteration #{iteration} | {datetime.now().strftime('%Y-%m-%d %H:%M:%S')}")
                print(f"{'='*120}")

                # Check if we need to reload blocked traders
                current_time = time.time()
                if current_time - self.last_reload_time >= self.reload_interval:
                    self.reload_blocked_traders()
                    self.last_reload_time = current_time
                
                # Check if we need to reload wallets
                if current_time - self.last_wallet_reload_time >= self.wallet_reload_interval:
                    self.reload_wallets()
                    self.last_wallet_reload_time = current_time

                # Step 1: Poll wallets
                print("\n[1/5] 📡 Polling wallets...")
                self.monitor.poll_once(blocked_traders=self.engine.blocked_traders)
                
                # Display polling time and update status tracker
                poll_time_str = f"{self.monitor.last_poll_duration:.2f}s"
                print(f"      ⏱️  Polling completed in {poll_time_str}")
                
                # Update bot status with iteration and poll time
                self.status_tracker.update(
                    iteration_count=iteration,
                    last_iteration=datetime.now().isoformat(),
                    last_poll_duration=self.monitor.last_poll_duration,
                    balance=self.engine.portfolio['balance'],
                    open_positions=len(self.engine.open_positions),
                    daily_pnl=self.engine.daily_pnl,
                    state='running'
                )

                # Step 2: Process signals
                print("[2/5] ⚡ Processing signals...", end=" ")
                processed_signals = self.process_new_signals()
                if processed_signals and len(processed_signals) > 0:
                    print("")  # New line after the "Processing signals..." message
                    for sig in processed_signals:
                        signal_icon = "🟢" if sig['type'] == 'BUY' else "🔴"
                        print(f"      {signal_icon} {sig['coin']:<6} {sig['direction']:<5} {sig['leverage']}x")

                # Step 3: Update positions
                print(f"[3/5] 🔄 Updating positions...", end=" ")
                self.update_open_positions()

                # Step 4: Save snapshot
                self.engine.save_portfolio_snapshot()

                # Step 5: Print summary
                print(f"\n[4/5] 📊 Current Status:")
                
                # Show signal statistics (today)
                filter_stats = self.engine.filter_stats.get_stats()
                total_signals = filter_stats['total_signals']
                positions_opened = filter_stats['positions_opened']
                signals_filtered = total_signals - positions_opened
                
                if total_signals > 0:
                    pass_rate = (positions_opened / total_signals) * 100
                    print(f"  📡 Signals today: {total_signals} detected → {positions_opened} opened ({pass_rate:.1f}% pass rate) | {signals_filtered} filtered")
                    
                    # Show top 3 filter reasons
                    filters = filter_stats['filters']
                    top_filters = sorted(filters.items(), key=lambda x: x[1], reverse=True)[:3]
                    if any(count > 0 for _, count in top_filters):
                        filter_reasons = []
                        for reason, count in top_filters:
                            if count > 0:
                                filter_reasons.append(f"{reason.replace('_', ' ').title()}: {count}")
                        if filter_reasons:
                            print(f"     Top filters: {' | '.join(filter_reasons)}")
                else:
                    print(f"  📡 Signals today: 0 detected")
                
                # Calculate time since last trade
                if self.engine.last_trade_timestamp:
                    time_since_trade = current_time - self.engine.last_trade_timestamp
                    days = int(time_since_trade // 86400)
                    hours = int((time_since_trade % 86400) // 3600)
                    minutes = int((time_since_trade % 3600) // 60)
                    
                    if days > 0:
                        last_trade_str = f"{days}d {hours}h {minutes}m ago"
                    elif hours > 0:
                        last_trade_str = f"{hours}h {minutes}m ago"
                    else:
                        last_trade_str = f"{minutes}m ago"
                    
                    print(f"  ⏱️  Last trade: {last_trade_str}")
                else:
                    print(f"  ⏱️  Last trade: No trades yet")
                
                print("─" * 120)
                self.print_summary()

                # Configuration reminder
                if iteration % 10 == 0:
                    margin_str = f"Dynamic: ${config.BASE_MARGIN_USD}×({config.MARGIN_MULTIPLIER_POOR}-{config.MARGIN_MULTIPLIER_EXCELLENT}x)"
                    print(f"\n⚙️  CONFIG: config_live.py | Margin: {margin_str} | TP: {config.TAKE_PROFIT_PCT}% | SL: {config.STOP_LOSS_PCT}% | Trail: {config.TRAILING_SL_TRIGGER_PCT}% | MaxPos: {config.MAX_CONCURRENT_POSITIONS} | DailyLimit: ${config.MAX_DAILY_LOSS_USD}")

                # Daily P&L warning
                if self.engine.daily_pnl <= -config.MAX_DAILY_LOSS_USD * 0.5:
                    print(f"\n⚠️  WARNING: Daily loss approaching limit (${self.engine.daily_pnl:.2f} / ${config.MAX_DAILY_LOSS_USD})")

                # Calculate time until next wallet reload
                time_since_wallet_reload = current_time - self.last_wallet_reload_time
                time_until_wallet_reload = self.wallet_reload_interval - time_since_wallet_reload
                total_seconds_until_reload = int(time_until_wallet_reload)
                minutes_until_reload = int(time_until_wallet_reload // 60)
                seconds_until_reload = int(time_until_wallet_reload % 60)

                # Sleep
                if total_seconds_until_reload < 60:
                    print(f"\n[5/5] 💤 Next check in {config.CHECK_INTERVAL_SECONDS}s | 🔄 Reloading wallets in {total_seconds_until_reload}s")
                else:
                    print(f"\n[5/5] 💤 Next check in {config.CHECK_INTERVAL_SECONDS}s | 🔄 Reloading wallets in {minutes_until_reload}m {seconds_until_reload}s")
                print("─" * 120)
                time.sleep(config.CHECK_INTERVAL_SECONDS)

        except KeyboardInterrupt:
            print(f"\n\n👋 Live trading stopped by user")

            # Graceful shutdown: stop the independent safety-monitor daemon thread
            # so it isn't orphaned mid force-close (CLAUDE.md: shutdown must close
            # cleanly). Guarded — safety_monitor is None when disabled in config.
            if getattr(self.engine, 'safety_monitor', None) is not None:
                try:
                    self.engine.safety_monitor.stop()
                    print("   🛡️  Safety monitor stopped cleanly")
                except Exception as e:
                    print(f"   ⚠️  Safety monitor stop error: {e}")

            # Final summary
            print(f"\n{'='*100}")
            print(f"FINAL SUMMARY - LIVE TRADING")
            print(f"{'='*100}")
            self.print_summary()

            print(f"\n📁 Data Files:")
            print(f"  Signals: {self.signals_file}")
            print(f"  Positions: {self.engine.positions_file}")
            print(f"  Trades: {self.engine.trades_file}")
            print(f"  Portfolio: {self.engine.portfolio_file}")


def main():
    """Main entry point"""
    # Parse command line arguments
    parser = argparse.ArgumentParser(
        description="Apexliquid Live Copy Trading System",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog="""
Examples:
  python3 run_live_bot.py --live    # Execute REAL trades (skip confirmation)
  python3 run_live_bot.py            # Default: LIVE mode (with confirmation)
        """
    )
    parser.add_argument('--live', action='store_true', help='Execute REAL trades (skip confirmation prompt)')
    args = parser.parse_args()
    
    # Determine if we skip confirmation
    if args.live:
        # Skip confirmation when --live flag is used
        os.environ['MOONDEV_LIVE_CONFIRMED'] = 'true'
    else:
        # Default: prompt for confirmation
        print("\n⚠️  ⚠️  ⚠️  LIVE TRADING MODE ⚠️  ⚠️  ⚠️")
    
    system = LiveCopyTradingSystem()
    system.run()


if __name__ == "__main__":
    main()

