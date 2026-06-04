#!/usr/bin/env python3
"""
LIVE Wallet Monitoring System - Poll wallets and detect BUY/SELL signals
⚠️ FOR LIVE TRADING - Uses separate data files
OPTIMIZED: Uses async polling for 2-3x faster wallet checking
"""

import json
import time
import asyncio
import signal
import sys
import pandas as pd
from datetime import datetime
from pathlib import Path
from typing import Optional
from hyperliquid_api import HyperliquidAPI
from hyperliquid_api_async import (
    HyperliquidAPIAsync,
    parse_positions,
    account_value_from_state,
)
from display_utils import print_signals_table, print_status_table
from csv_utils import safe_csv_append, initialize_csv_with_schema, get_schema
from wallet_database_helpers import load_active_wallets, load_disabled_wallets

class WalletMonitorLive:
    """Monitor multiple wallets for position changes - LIVE TRADING VERSION"""

    def __init__(self, wallets_file: str = "data/live_trading_wallets.json", trades_file: str = "data/live_trades.csv"):
        import config_live as config
        self.api = HyperliquidAPI()
        # Throttle the async poller to Hyperliquid's /info budget (configurable).
        # Defaults are conservative if the keys are absent (older configs).
        self.api_async = HyperliquidAPIAsync(
            rate_limit_calls=getattr(config, 'API_RATE_LIMIT_CALLS', 8),
            rate_limit_period=getattr(config, 'API_RATE_LIMIT_PERIOD', 1.0),
        )  # NEW: Async API for parallel polling
        self.wallets = self.load_wallets(wallets_file)
        self.previous_state = {}  # Store previous positions for comparison
        self.uninitialized_wallets = set()  # Wallets that failed init — skip until baseline
        self.signals_file = Path("data/live_wallet_signals.csv")
        self.start_time = datetime.now()  # Track when bot started
        self.trades_file = Path(trades_file)  # For statistics - configurable for paper/live
        self._shutdown_requested = False  # Flag for graceful shutdown
        self.last_poll_duration = 0.0  # Track last polling time in seconds

        # Initialize or migrate signals CSV to expected schema (adds SignID)
        self._ensure_signals_schema()

        # Prepare SignID sequence from existing file
        self.signal_seq = self._init_signal_seq()

        # Silent initialization - details shown in main summary
        self._initialize_state()

    def _ensure_signals_schema(self):
        """Ensure live_wallet_signals.csv matches current schema (migrate if needed)."""
        expected = get_schema('live_wallet_signals.csv')
        if self.signals_file.exists():
            try:
                # Try strict read to validate schema
                from csv_utils import safe_csv_read, CSVValidationError
                safe_csv_read(self.signals_file, expected_columns=expected, validate_schema=True)
            except Exception:
                # Backup and recreate with new schema
                backup = self.signals_file.with_suffix(self.signals_file.suffix + f".backup_{datetime.now().strftime('%Y%m%d_%H%M%S')}")
                try:
                    self.signals_file.rename(backup)
                    print(f"  🗃️  Migrated {self.signals_file.name} → {backup.name} (schema update)")
                except Exception as e:
                    print(f"  ⚠️  Could not backup signals CSV: {e}")
                initialize_csv_with_schema(self.signals_file, expected, overwrite=True)
        else:
            initialize_csv_with_schema(self.signals_file, expected, overwrite=True)

    def _init_signal_seq(self) -> int:
        """Initialize sequence counter from existing CSV SignID field."""
        try:
            if not self.signals_file.exists():
                return 0
            df = pd.read_csv(self.signals_file, usecols=['SignID'])
            if df.empty:
                return 0
            # Extract numeric part: S######
            nums = (
                df['SignID']
                .astype(str)
                .str.strip()
                .str.replace('^S', '', regex=True)
                .str.extract(r'^(\d+)$')[0]
                .dropna()
                .astype(int)
            )
            return int(nums.max()) if not nums.empty else 0
        except Exception:
            return 0

    def _new_signal_id(self) -> str:
        self.signal_seq += 1
        return f"S{self.signal_seq:06d}"

    def _initialize_state(self):
        """Initialize previous_state with current positions to avoid false BUY signals on startup"""
        for address in self.wallets:
            try:
                current_positions = self.get_wallet_positions(address)
                if current_positions is None:
                    # Fetch failed — keep wallet uninitialized so the next cycle
                    # establishes the baseline once HL is responsive. Treating
                    # this as {} would let the first successful poll fire BUY
                    # signals for every existing position.
                    self.uninitialized_wallets.add(address)
                    continue
                self.previous_state[address] = current_positions
            except Exception as e:
                print(f"  ⚠️ Error initializing {address[:10]}...: {str(e)}")
                # Don't set empty state — mark as uninitialized so we skip signals until baseline
                self.uninitialized_wallets.add(address)
        if self.uninitialized_wallets:
            print(f"  ⚠️ {len(self.uninitialized_wallets)} wallets failed init — will retry next cycle")

    def load_wallets(self, wallets_file: str) -> list:
        """Load wallet addresses from JSON file, excluding disabled wallets"""
        # Use helper function that supports both old and new formats
        active_wallets = load_active_wallets(wallets_file)
        
        # Disabled wallets tracked silently (visible in dashboard)
        return active_wallets

    def get_wallet_positions(self, address: str) -> Optional[dict]:
        """Get all positions for a wallet as a dict keyed by coin.

        Returns None when the fetch failed (so the caller can skip this wallet
        for the cycle instead of mistaking it for "wallet closed everything").
        """
        positions = self.api.get_open_positions(address)
        if positions is None:
            return None

        positions_dict = {}
        for pos in positions:
            positions_dict[pos['coin']] = pos
        return positions_dict

    def detect_signals(self, address: str, current_positions: dict, previous_positions: dict, trader_account_value: float = 0) -> list:
        """
        Compare current and previous positions to detect signals

        Args:
            address: Wallet address
            current_positions: Current positions dict
            previous_positions: Previous positions dict
            trader_account_value: Total account value of the trader (for margin % calculation)

        Returns list of signals:
            [
                {
                    'signal_type': 'BUY',
                    'coin': 'BTC',
                    'direction': 'LONG',
                    'size': 0.1,
                    'leverage': 10,
                    'entry_price': 50000.0,
                    'position_value': 5000.0,
                    'trader_account_value': 10000.0  # NEW: for margin % filter
                }
            ]
        """
        signals = []

        # Check for new positions (BUY signal)
        for coin, position in current_positions.items():
            if coin not in previous_positions:
                # Calculate unleveraged position value (true capital exposure)
                unleveraged_position_value = position['size'] * position['entry_price']
                
                # Calculate skin-in-game percentage
                skin_in_game_pct = 0
                if trader_account_value > 0:
                    skin_in_game_pct = (unleveraged_position_value / trader_account_value) * 100
                
                # New position opened
                signals.append({
'SignID': self._new_signal_id(),
                    'timestamp': datetime.now().isoformat(),
                    'wallet_address': address,
                    'signal_type': 'BUY',
                    'coin': coin,
                    'direction': position['direction'],
                    'size': position['size'],
                    'leverage': int(position['leverage']),  # Convert to int for API compatibility
                    'margin_type': position.get('margin_type', ''),
                    'entry_price': position['entry_price'],
                    'position_value': unleveraged_position_value,  # FIXED: Use calculated value, not API field
                    'trader_account_value': trader_account_value,
                    'unleveraged_position_value': unleveraged_position_value,
                    'skin_in_game_pct': skin_in_game_pct
                })

        # Check for closed positions (SELL signal)
        for coin, position in previous_positions.items():
            if coin not in current_positions:
                # Calculate unleveraged position value
                unleveraged_position_value = position['size'] * position['entry_price']

                # Calculate skin-in-game percentage
                skin_in_game_pct = 0
                if trader_account_value > 0:
                    skin_in_game_pct = (unleveraged_position_value / trader_account_value) * 100

                # Position closed
                signals.append({
'SignID': self._new_signal_id(),
                    'timestamp': datetime.now().isoformat(),
                    'wallet_address': address,
                    'signal_type': 'SELL',
                    'coin': coin,
                    'direction': position['direction'],
                    'size': position['size'],
                    'leverage': position['leverage'],
                    'margin_type': position.get('margin_type', ''),
                    'entry_price': position['entry_price'],
                    'position_value': unleveraged_position_value,  # FIXED: Use calculated value
                    'trader_account_value': trader_account_value,
                    'unleveraged_position_value': unleveraged_position_value,
                    'skin_in_game_pct': skin_in_game_pct
                })

        # Check for size changes (partial close = SELL, size increase = BUY)
        # Use tolerance to avoid false signals from floating point precision
        SIZE_CHANGE_THRESHOLD = 0.001  # 0.1% minimum change

        for coin in current_positions.keys():
            if coin in previous_positions:
                current_size = current_positions[coin]['size']
                previous_size = previous_positions[coin]['size']

                # Calculate percentage change
                if previous_size > 0:
                    size_change_pct = abs(current_size - previous_size) / previous_size

                    # Only trigger if change is significant (> 0.1%)
                    if size_change_pct > SIZE_CHANGE_THRESHOLD:
                        if current_size < previous_size:
                            # Partial close - calculate for reduced size
                            size_change = previous_size - current_size
                            unleveraged_position_value = size_change * current_positions[coin]['entry_price']
                            
                            skin_in_game_pct = 0
                            if trader_account_value > 0:
                                skin_in_game_pct = (unleveraged_position_value / trader_account_value) * 100
                            
                            signals.append({
'SignID': self._new_signal_id(),
                                'timestamp': datetime.now().isoformat(),
                                'wallet_address': address,
                                'signal_type': 'SELL',
                                'coin': coin,
                                'direction': current_positions[coin]['direction'],
                                'size': size_change,  # Size reduced
                                'leverage': int(current_positions[coin]['leverage']),  # Convert to int
                                'margin_type': current_positions[coin].get('margin_type', ''),
                                'entry_price': current_positions[coin]['entry_price'],
                                'position_value': unleveraged_position_value,  # FIXED: Use calculated value
                                'trader_account_value': trader_account_value,
                                'unleveraged_position_value': unleveraged_position_value,
                                'skin_in_game_pct': skin_in_game_pct
                            })
                        elif current_size > previous_size:
                            # Position increased - calculate for added size
                            size_change = current_size - previous_size
                            unleveraged_position_value = size_change * current_positions[coin]['entry_price']

                            skin_in_game_pct = 0
                            if trader_account_value > 0:
                                skin_in_game_pct = (unleveraged_position_value / trader_account_value) * 100

                            signals.append({
'SignID': self._new_signal_id(),
                                'timestamp': datetime.now().isoformat(),
                                'wallet_address': address,
                                'signal_type': 'BUY',
                                'coin': coin,
                                'direction': current_positions[coin]['direction'],
                                'size': size_change,  # Size increased
                                'leverage': int(current_positions[coin]['leverage']),  # Convert to int
                                'margin_type': current_positions[coin].get('margin_type', ''),
                                'entry_price': current_positions[coin]['entry_price'],
                                'position_value': unleveraged_position_value,  # FIXED: Use calculated value
                                'trader_account_value': trader_account_value,
                                'unleveraged_position_value': unleveraged_position_value,
                                'skin_in_game_pct': skin_in_game_pct
                            })

        return signals

    def log_signal(self, signal: dict):
        """Log a signal to CSV"""
        # Reorder to the canonical schema before appending. The signal dicts in
        # detect_signals() list margin_type right after leverage, but the schema
        # (and the on-disk file) put it last; safe_csv_append validates column
        # ORDER strictly, so build the row in schema order to avoid a mismatch.
        schema = get_schema('live_wallet_signals.csv')
        df = pd.DataFrame([signal])[schema]
        safe_csv_append(
            df,
            self.signals_file,
            schema
        )

    def poll_once(self, blocked_traders=None, render_tables: bool = True):
        """
        Poll all wallets once and detect signals
        Uses async polling for 2-3x speed improvement
        
        Args:
            blocked_traders: Optional set of blocked wallet addresses
            render_tables: If True, prints wallet/status/signals tables; if False, returns data only
        
        Returns:
            dict with keys: wallet_data, signals, counters, last_poll_duration
        """
        import asyncio
        
        poll_start_time = time.time()  # Start timing
        
        if blocked_traders is None:
            blocked_traders = set()

        all_signals = []  # BUFFER signals instead of printing immediately
        wallet_data = []   # NEW: Collect wallet data for table display

        # Signal type counters
        new_positions = 0      # BUY signals for new positions
        closed_positions = 0   # SELL signals for closed positions
        increased_positions = 0  # BUY signals for size increases
        decreased_positions = 0  # SELL signals for size decreases

        # ASYNC POLLING: Get all wallet positions in parallel
        try:
            loop = asyncio.get_event_loop()
        except RuntimeError:
            loop = asyncio.new_event_loop()
            asyncio.set_event_loop(loop)
        
        # Single batch fetch: each wallet's clearinghouseState is fetched ONCE,
        # then positions and account value are derived locally (parse_positions /
        # account_value_from_state). Previously this made TWO batches over all
        # wallets (get_wallet_positions_batch + get_user_states_batch), each of
        # which fetched clearinghouseState per wallet — doubling API volume for
        # data that lives in the same response. Halves calls per cycle.
        wallet_states_dict = loop.run_until_complete(
            self.api_async.get_wallet_states_batch(self.wallets)
        )

        # Process results
        for i, address in enumerate(self.wallets, 1):
            try:
                # Derive current positions from the single state fetch.
                # parse_positions preserves the P0 #3 contract: None (fetch failed)
                # stays distinct from [] (genuinely no positions).
                positions_list = parse_positions(wallet_states_dict.get(address))

                # P0 #3 guard: None means the batch fetch FAILED for this wallet
                # (timeout / 429 / 5xx). Treating it as [] would close every
                # mirrored position from this wallet — exactly the mass-spurious-
                # close bug. Skip this wallet for this cycle; previous_state is
                # left untouched so the next cycle re-evaluates from the real
                # baseline once HL recovers.
                if positions_list is None:
                    # Track consecutive failures for alerting.
                    fcount = getattr(self, '_fetch_fail_counts', None)
                    if fcount is None:
                        self._fetch_fail_counts = {}
                        fcount = self._fetch_fail_counts
                    fcount[address] = fcount.get(address, 0) + 1
                    # First failure: quiet. Repeated failures: warn loudly.
                    if fcount[address] == 1:
                        print(f"  ⏭️  {address[:10]}…: position fetch failed — skipping this cycle (will retry)")
                    elif fcount[address] in (4, 8, 16):
                        print(f"  🚨 {address[:10]}…: {fcount[address]} consecutive position-fetch failures — HL may be down for this wallet")
                    self.uninitialized_wallets.add(address)
                    wallet_data.append({
                        'address': address,
                        'positions': 0,
                        'account_value': 0,
                        'total_exposure': 0,
                        'signals': [],
                        'blocked': address in blocked_traders,
                        'current_positions': {},
                        'fetch_failed': True,
                    })
                    continue

                # Successful fetch — clear any failure counter.
                if getattr(self, '_fetch_fail_counts', None) and address in self._fetch_fail_counts:
                    del self._fetch_fail_counts[address]
                self.uninitialized_wallets.discard(address)

                # Convert list to dict keyed by coin (same format as before)
                current_positions = {}
                for pos in positions_list:
                    current_positions[pos['coin']] = pos

                # Account value comes from the SAME state object (no second fetch).
                trader_account_value = account_value_from_state(wallet_states_dict.get(address))

                # Get previous state
                previous_positions = self.previous_state.get(address, {})

                # Detect signals with account value
                signals = self.detect_signals(address, current_positions, previous_positions, trader_account_value)

                # Calculate total exposure (sum of all position values)
                total_exposure = sum(pos.get('position_value', 0) for pos in current_positions.values())

                # Store wallet data for table display
                wallet_data.append({
                    'address': address,
                    'positions': len(current_positions),
                    'account_value': trader_account_value,
                    'total_exposure': total_exposure,
                    'signals': signals,
                    'blocked': address in blocked_traders,
                    'current_positions': current_positions  # Add position details for display
                })

                # Count signal types
                for signal in signals:
                    signal_type = signal['signal_type']
                    coin = signal['coin']
                    
                    if signal_type == 'BUY':
                        # Check if new position or increase
                        if coin not in previous_positions:
                            new_positions += 1
                        else:
                            increased_positions += 1
                    elif signal_type == 'SELL':
                        # Check if full close or partial
                        if coin not in current_positions:
                            closed_positions += 1
                        else:
                            decreased_positions += 1

                # Safety net: if a single wallet generates an absurd number of signals,
                # something is wrong with state tracking -- skip and log a warning
                MAX_SIGNALS_PER_WALLET = 10
                if len(signals) > MAX_SIGNALS_PER_WALLET:
                    print(f"  🚨 SIGNAL FLOOD: {address[:8]}... generated {len(signals)} signals in one cycle (max {MAX_SIGNALS_PER_WALLET}) -- skipping this wallet this cycle to prevent runaway trades")
                    # Still update state so next cycle has correct baseline
                    self.previous_state[address] = current_positions
                    continue

                # Deduplicate signals within this cycle (wallet+coin+signal_type key)
                seen = set()
                deduped_signals = []
                for sig in signals:
                    key = (sig['wallet_address'], sig['coin'], sig['signal_type'], sig['direction'])
                    if key not in seen:
                        seen.add(key)
                        deduped_signals.append(sig)
                    else:
                        print(f"  ⚠️ Duplicate signal dropped: {sig['signal_type']} {sig['coin']} from {address[:8]}...")
                signals = deduped_signals

                # BUFFER signals (don't print yet)
                all_signals.extend(signals)

                # Update previous state
                self.previous_state[address] = current_positions

            except Exception as e:
                # Log the error so we can diagnose wallet polling failures
                print(f"  ⚠️ Error processing wallet {address[:8]}...: {e}")
                # Still add wallet to data with error state
                wallet_data.append({
                    'address': address,
                    'positions': 0,
                    'account_value': 0,
                    'total_exposure': 0,
                    'signals': [],
                    'blocked': address in blocked_traders,
                    'current_positions': {}  # Empty positions for error state
                })

        # Import config to get MIN_SIGNAL_VALUE_USD threshold
        import config_live as config
        
        # Calculate and store polling duration
        poll_end_time = time.time()
        self.last_poll_duration = poll_end_time - poll_start_time
        
        if render_tables:
            # Display wallet polling table
            from display_utils import print_wallet_polling_table
            print_wallet_polling_table(wallet_data, config.MIN_SIGNAL_VALUE_USD)
            
            # Print bot status table with statistics
            from display_utils import print_status_table
            print_status_table(self.trades_file, self.start_time)
        
        # Always log signals
        if all_signals:
            for signal in all_signals:
                self.log_signal(signal)
            if render_tables:
                # Display in nice table
                print_signals_table(all_signals)
        else:
            if render_tables:
                print("\nℹ️  No new signals")

        # Return data for callers that want to render their own dashboard
        return {
            'wallet_data': wallet_data,
            'signals': all_signals,
            'counters': {
                'new_positions': new_positions,
                'closed_positions': closed_positions,
                'increased_positions': increased_positions,
                'decreased_positions': decreased_positions
            },
            'last_poll_duration': self.last_poll_duration
        }

    def run(self, poll_interval: int = 15):
        """Run monitoring loop"""
        # Set up signal handlers for graceful shutdown
        def signal_handler(signum, frame):
            print(f"\n\n⚠️  Received interrupt signal (Ctrl+C)")
            self._shutdown_requested = True
        
        signal.signal(signal.SIGINT, signal_handler)
        signal.signal(signal.SIGTERM, signal_handler)
        
        print(f"\n🚀 Starting LIVE monitoring loop...")
        print(f"  ⚠️  REAL MONEY AT RISK")
        print(f"  Press Ctrl+C to stop\n")

        try:
            iteration = 0
            while not self._shutdown_requested:
                iteration += 1
                print(f"\n{'='*80}")
                print(f"⚠️ LIVE MONITORING | ITERATION #{iteration}")
                print(f"{'='*80}")

                self.poll_once()

                # Check for shutdown during sleep
                print(f"\n💤 Sleeping for {poll_interval} seconds...")
                for _ in range(poll_interval):
                    if self._shutdown_requested:
                        break
                    time.sleep(1)

        except Exception as e:
            print(f"\n❌ Unexpected error: {e}")
        finally:
            # Clean up async resources
            print(f"\n\n👋 LIVE monitoring stopped")
            print(f"  Total signals logged to: {self.signals_file}")
            print("\n🧹 Cleaning up async connections...")
            try:
                loop = asyncio.get_event_loop()
                if loop.is_running():
                    loop.run_until_complete(self.api_async.close())
                else:
                    asyncio.run(self.api_async.close())
            except Exception as e:
                print(f"  Warning: Error during cleanup: {e}")
            print("✅ Cleanup complete")


def main():
    """Main function"""
    print("="*80)
    print("🌙 LIVE WALLET MONITORING SYSTEM 🚀")
    print("⚠️ FOR LIVE TRADING - REAL MONEY AT RISK")
    print("="*80)

    monitor = WalletMonitorLive()

    # Run monitoring loop
    monitor.run(poll_interval=15)


if __name__ == "__main__":
    main()
