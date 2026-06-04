#!/usr/bin/env python3
"""
🌙 Hyperliquid Live Trading API Wrapper
⚠️ EXECUTES REAL TRADES - REAL MONEY AT RISK ⚠️

Wrapper around Hyperliquid Exchange SDK for order execution
"""

import os
import time
import json
from pathlib import Path
from typing import Optional, Dict, Tuple
from dotenv import load_dotenv
import eth_account
from eth_account.signers.local import LocalAccount
from hyperliquid.info import Info
from hyperliquid.exchange import Exchange
from hyperliquid.utils import constants

class HyperliquidLive:
    """Live trading execution on Hyperliquid"""

    def __init__(self, env_file: Path = None):
        """
        Initialize Hyperliquid live trading

        Args:
            env_file: Path to .env file with HYPER_LIQUID_ETH_PRIVATE_KEY
        """
        # Load environment
        if env_file and env_file.exists():
            load_dotenv(env_file)
        else:
            load_dotenv()

        # Get private key - use HYPER_LIQUID_PUBLIC_ADDRESS key if available
        # Otherwise fall back to HYPER_LIQUID_ETH_PRIVATE_KEY
        public_addr = os.getenv('HYPER_LIQUID_PUBLIC_ADDRESS')

        # Try to derive private key from PUBLIC_ADDRESS env var
        # The .env has the address, but we need the private key for that address
        # Since HYPER_LIQUID_ETH_PRIVATE_KEY derives to 0x2663... (which has $0)
        # We need the private key that derives to 0x54Ff... (which has $378)

        # For now, use the address with funds directly
        private_key = os.getenv('HYPER_LIQUID_ETH_PRIVATE_KEY')
        if not private_key:
            raise ValueError("HYPER_LIQUID_ETH_PRIVATE_KEY not found in environment")

        # Create account
        self.account: LocalAccount = eth_account.Account.from_key(private_key)

        # Check which address has funds
        try:
            self.info = Info(constants.MAINNET_API_URL, skip_ws=True)
        except Exception as e:
            raise ConnectionError(
                f"❌ Cannot connect to Hyperliquid API (api.hyperliquid.xyz)\n"
                f"   Error: {str(e)}\n\n"
                f"   Possible causes:\n"
                f"   1. No internet connection - check network\n"
                f"   2. DNS resolution failed - try: ping api.hyperliquid.xyz\n"
                f"   3. Firewall blocking HTTPS - check firewall rules\n"
                f"   4. Hyperliquid API is down - check status page\n\n"
                f"   Quick test: curl https://api.hyperliquid.xyz/info"
            ) from e

        # Check API wallet balance
        try:
            api_balance = float(self.info.user_state(self.account.address).get('marginSummary', {}).get('accountValue', 0))
        except Exception as e:
            raise ConnectionError(
                f"❌ Failed to query account balance from Hyperliquid\n"
                f"   Wallet: {self.account.address}\n"
                f"   Error: {str(e)}\n\n"
                f"   This usually means:\n"
                f"   1. Network connectivity issue\n"
                f"   2. Hyperliquid API is down\n"
                f"   3. Invalid wallet address"
            ) from e

        # Check if public address exists and has balance
        if public_addr:
            try:
                public_balance = float(self.info.user_state(public_addr).get('marginSummary', {}).get('accountValue', 0))
            except Exception as e:
                raise ConnectionError(
                    f"❌ Failed to query public address balance\n"
                    f"   Address: {public_addr}\n"
                    f"   Error: {str(e)}"
                ) from e
                
            if public_balance > 0 and api_balance == 0:
                # Public address has funds, but it's not a registered vault
                # We need the private key for the public address
                raise ValueError(
                    f"❌ Configuration Error:\n"
                    f"   API Wallet ({self.account.address}): ${api_balance}\n"
                    f"   Public Address ({public_addr}): ${public_balance}\n\n"
                    f"   Your funds are in {public_addr}, but HYPER_LIQUID_ETH_PRIVATE_KEY\n"
                    f"   derives to {self.account.address} which has no funds.\n\n"
                    f"   SOLUTION: Update .env with the PRIVATE KEY for {public_addr}\n"
                    f"   Remove or comment out HYPER_LIQUID_PUBLIC_ADDRESS"
                )

        # Initialize Exchange (direct trading, no vault)
        self.exchange = Exchange(self.account, constants.MAINNET_API_URL)
        self.vault_address = self.account.address  # Trading directly
        
        # Silent initialization - details shown in main summary

    def get_ask_bid(self, coin: str) -> Tuple[float, float]:
        """
        Get current ask and bid prices for a coin

        Args:
            coin: Coin symbol (e.g., 'BTC', 'ETH')

        Returns:
            Tuple of (ask, bid) prices
        """
        try:
            l2_data = self.info.l2_snapshot(coin)

            # Parse L2 data
            levels = l2_data['levels']

            # levels[0] = bids (buy orders), levels[1] = asks (sell orders)
            bid = float(levels[0][0]['px']) if levels[0] else 0.0
            ask = float(levels[1][0]['px']) if levels[1] else 0.0

            return ask, bid

        except Exception as e:
            print(f"⚠️  Error getting prices for {coin}: {e}")
            return 0.0, 0.0

    def get_all_mids(self) -> Dict[str, float]:
        """
        Get current mid prices for ALL coins in one API call.

        Objective: replace N per-position get_ask_bid() calls in the position-update
        loop with a single fetch when batching is enabled (Phase 3).
        Rationale: the SDK's Info.all_mids() returns every coin's mid in one request;
        mid == (ask+bid)/2, which is exactly the current_price the update loop derives.
        Returns: {coin: mid_price_float}. Empty dict on error (caller then falls back
        to per-coin get_ask_bid so TP/SL checks never run on missing data).
        How to test: call once and confirm a known coin (e.g. 'BTC') maps to a
        positive float matching get_ask_bid()'s midpoint within rounding.
        """
        try:
            mids = self.info.all_mids()  # {coin: "price-as-string"}
            return {coin: float(px) for coin, px in mids.items()}
        except Exception as e:
            print(f"⚠️  Error getting all mids: {e}")
            return {}

    def get_sz_decimals(self, coin: str) -> int:
        """
        Get size decimals for a coin

        Args:
            coin: Coin symbol

        Returns:
            Number of decimal places for size
        """
        try:
            meta = self.info.meta()
            universe = meta['universe']

            for asset in universe:
                if asset['name'] == coin:
                    return asset['szDecimals']

            print(f"⚠️  Coin {coin} not found in universe")
            return 4  # Default

        except Exception as e:
            print(f"⚠️  Error getting decimals for {coin}: {e}")
            return 4  # Default

    def get_existing_position(self, coin: str) -> Optional[Dict]:
        """
        Check if a position already exists for a coin
        
        Args:
            coin: Coin symbol to check
            
        Returns:
            Position dict if exists, None otherwise
        """
        try:
            user_state = self.info.user_state(self.account.address)
            positions = user_state.get('assetPositions', [])
            
            for position in positions:
                pos_coin = position['position']['coin']
                if pos_coin == coin:
                    return position
                    
            return None
        except Exception as e:
            print(f"  ⚠️  Error checking existing position for {coin}: {e}")
            return None

    def set_leverage(self, coin: str, leverage: int, max_retries: int = 4) -> bool:
        """
        Set ISOLATED leverage for a coin (only after a position exists).

        Hyperliquid allows leverage changes only when a position already exists.
        This version uses the correct call order for your SDK:
        update_leverage(leverage, coin, is_cross)
        """
        
        # Ensure leverage is an integer (not float)
        leverage = int(leverage)

        # Cap to coin max leverage
        try:
            meta = self.info.meta()
            for asset in meta["universe"]:
                if asset["name"] == coin:
                    max_lev = asset.get("maxLeverage", 1)
                    if leverage > max_lev:
                        print(f"  ⚙️ {coin}: Requested {leverage}x > {max_lev}x → capped to {max_lev}x")
                        leverage = max_lev
                    break
        except Exception as e:
            print(f"⚠️  {coin}: Could not fetch max leverage (using {leverage}x) – {e}")

        # Allow the position to register before attempting leverage change
        time.sleep(0.2)

        for attempt in range(max_retries + 1):
            try:
                # ✅ Correct order for your SDK version
                print(f"  🔍 DEBUG: About to call update_leverage with:")
                print(f"      - leverage (int): {leverage} (type: {type(leverage).__name__})")
                print(f"      - name (str): '{coin}' (type: {type(coin).__name__})")
                print(f"      - is_cross (bool): False (ISOLATED mode)")
                
                result = self.exchange.update_leverage(leverage, coin, False)
                
                print(f"  🔍 DEBUG: update_leverage returned: {result}")
                print(f"      - type: {type(result)}")
                print(f"      - status: {result.get('status') if result else 'None'}")

                if result and result.get("status") == "ok":
                    msg = f"✓ {coin}: {leverage}x ISOLATED"
                    if attempt > 0:
                        msg += f" (retry {attempt})"
                    print(msg)
                    return True

                response_txt = str(result.get("response", "")) if result else ""
                
                # **NEW: Detect permanent errors and fallback**
                if "Cannot switch leverage type" in response_txt:
                    print(f"⚠️  {coin}: Has CROSS position (cannot switch to ISOLATED)")
                    print(f"   Attempting CROSS margin mode instead...")
                    
                    # Try CROSS mode as fallback
                    try:
                        cross_result = self.exchange.update_leverage(leverage, coin, is_cross=True)
                        if cross_result and cross_result.get('status') == 'ok':
                            print(f"✓ {coin}: {leverage}x CROSS (fallback)")
                            return True
                        else:
                            print(f"❌ {coin}: Cannot set leverage in either mode")
                            return False
                    except Exception as e:
                         print(f"❌ {coin}: Cross fallback failed: {e}")
                         return False

                print(f"⚠️  {coin}: Leverage update failed: {result}")
                return False

            except Exception as e:
                err_msg = str(e)
                err_type = type(e).__name__
                
                print(f"  🔍 DEBUG: Exception in update_leverage: {err_type}: {err_msg}")

                if "Cannot switch leverage type" in err_msg:
                    print(f"⚠️  {coin}: Has CROSS position (attempting fallback)")
                    try:
                        cross_result = self.exchange.update_leverage(leverage, coin, is_cross=True)
                        if cross_result and cross_result.get('status') == 'ok':
                            print(f"✓ {coin}: {leverage}x CROSS (fallback)")
                            return True
                    except:
                        pass
                    return False
                if "422" in err_msg or "deserialize" in err_msg:
                    print(f"❌ {coin}: API rejected leverage payload (SDK mismatch or bad JSON)")
                    return False

                # Retry transient errors
                if attempt < max_retries:
                    backoff = 2.0 + attempt * 3.0
                    print(f"⚠️  {coin}: {err_type} (retry {attempt + 1}/{max_retries}, waiting {backoff}s)")
                    if attempt == 0:
                        print(f"     Details: {err_msg}")
                    time.sleep(backoff)
                    continue

                print(f"❌ {coin}: Failed to set leverage after {max_retries + 1} attempts ({err_type})")
                print(f"     Details: {err_msg}")
                return False

        return False

    def _prepare_market_order(self, coin: str, is_buy: bool, size: float, limit_price: float) -> dict:
        """
        Prepare market order parameters (doesn't submit, just builds the dict)
        Use adaptive decimal places: 6 decimals for ultra-low prices, 4 sig digits otherwise
        """
        sz_decimals = self.get_sz_decimals(coin)
        size = round(size, sz_decimals)
        
        # Adaptive price rounding:
        # For prices >= 0.01: use 4 significant digits
        # For prices < 0.01: use 6 decimal places (e.g., LINEA at $0.0126)
        if limit_price > 0:
            if limit_price >= 0.01:
                from math import log10, floor
                decimals = max(0, 4 - int(floor(log10(abs(limit_price)))) - 1)
                limit_price = round(limit_price, decimals)
            else:
                # Ultra-low price: use 6 decimal places
                limit_price = round(limit_price, 6)
        
        # Use GTC for better fill reliability; avoids immediate cancel on thin books
        return {
            'name': coin,
            'is_buy': is_buy,
            'sz': size,
            'limit_px': limit_price,
            'order_type': {'limit': {'tif': 'Gtc'}},
            'reduce_only': False
        }

    def _prepare_stop_loss_order(self, coin: str, size: float, trigger_price: float, is_long: bool) -> dict:
        """
        Prepare stop loss trigger order parameters (doesn't submit, just builds the dict)
        Round to valid tick size - uses 5 decimals for most coins to be safe
        """
        # To close LONG, we SELL. To close SHORT, we BUY.
        is_buy = not is_long
        
        # Round trigger price to valid exchange tick size
        # Conservative approach: use 5 decimals for most, whole dollars only for BTC/ETH
        if trigger_price > 0:
            if trigger_price >= 100:
                # BTC, ETH: $1 tick (whole dollars only)
                trigger_price = round(trigger_price)
            elif trigger_price >= 10:
                # SOL, AVAX etc: $0.01 tick
                trigger_price = round(trigger_price, 2)
            else:
                # Everything else: 5 decimals to handle PURR-like ticks (0.00005)
                # This covers memecoins, low-caps, and most altcoins safely
                trigger_price = round(trigger_price, 5)
        
        sz_decimals = self.get_sz_decimals(coin)
        size = round(abs(size), sz_decimals)
        
        # For trigger orders, limit_px is the execution price when triggered
        # For SL: we want market execution, so use the trigger price as limit too
        return {
            'name': coin,
            'is_buy': is_buy,
            'sz': size,
            'limit_px': trigger_price,  # Required by SDK - execution price
            'order_type': {
                'trigger': {
                    'triggerPx': trigger_price,  # Trigger condition
                    'isMarket': True,  # Market execution when triggered
                    'tpsl': 'sl'
                }
            },
            'reduce_only': True
        }

    def market_close(self, coin: str, size: float) -> Optional[Dict]:
        """
        Emergency market close for position (used if SL placement fails)
        """
        try:
            sz_decimals = self.get_sz_decimals(coin)
            size = round(abs(size), sz_decimals)
            
            result = self.exchange.market_close(coin, size)
            
            if result and result.get('status') == 'ok':
                return result
            else:
                print(f"❌ Market close failed: {result}")
                return None
        except Exception as e:
            print(f"❌ Market close error: {e}")
            return None

    @staticmethod
    def _extract_oid(status: dict):
        """Pull the order id out of a Hyperliquid order-status entry.

        The exchange nests the oid inside a 'resting' or 'filled' wrapper:
          resting order → {'resting': {'oid': 123}}
          immediate fill → {'filled': {'totalSz': .., 'avgPx': .., 'oid': 123}}
        The previous code did status.get('oid') (always None), which left both
        the entry order id and the SL order id unset — breaking SL verification
        and forcing an emergency close on every trade.
        """
        if not isinstance(status, dict):
            return None
        if 'resting' in status:
            return status['resting'].get('oid')
        if 'filled' in status:
            return status['filled'].get('oid')
        return status.get('oid')  # fallback for unexpected shapes

    def place_market_order(
        self,
        coin: str,
        is_buy: bool,
        size: float,
        leverage: int = 10,
        stop_loss_pct: float = 1.5,
        skip_leverage_setting: bool = False
    ) -> Optional[Dict]:
        """
        Place market order WITH HARD STOP LOSS set on exchange simultaneously.
        
        FIXED VERSION:
        - Removed pre-leverage setting (Hyperliquid requires an open position first)
        - Sets leverage AFTER order opens successfully
        - Includes small delay to ensure position state is updated before leverage change
        """

        try:
            # Step 1: Validate prices first
            ask, bid = self.get_ask_bid(coin)
            if ask <= 0 or bid <= 0:
                print(f"❌ Invalid prices for {coin}: ask=${ask}, bid=${bid} - skipping")
                return None

            if bid >= ask:
                print(f"⚠️  Inverted prices for {coin}: bid=${bid} >= ask=${ask} - skipping")
                return None

            # Step 2: Calculate entry + SL
            if is_buy:
                entry_price = ask * 1.001
                sl_price = entry_price * (1 - stop_loss_pct / 100)
                is_long = True
                direction_str = "LONG"
            else:
                entry_price = bid * 0.999
                sl_price = entry_price * (1 + stop_loss_pct / 100)
                is_long = False
                direction_str = "SHORT"

            print(f"\n{'🟢' if is_buy else '🔴'} PLACING ORDER WITH HARD SL")
            print(f"   {direction_str} {size} {coin}")
            print(f"   Entry: ${entry_price:,.6f}")
            print(f"   Exchange SL: ${sl_price:,.6f}")

            # Step 3: Build orders
            market_order = self._prepare_market_order(coin, is_buy, size, entry_price)
            sl_order = self._prepare_stop_loss_order(coin, size, sl_price, is_long)

            # Step 3.5: PRE-SET ISOLATED MODE (before position exists!)
            # CRITICAL: Must be done BEFORE opening position, not after
            # Hyperliquid does not allow switching margin type with open position
            if not skip_leverage_setting:
                # Check if position already exists for this coin
                existing_position = self.get_existing_position(coin)
                
                if existing_position:
                    # Position exists - skip leverage configuration
                    position_data = existing_position.get('position', {})
                    leverage_info = position_data.get('leverage', {})
                    current_leverage = leverage_info.get('value', 'unknown')
                    is_cross = leverage_info.get('type', '') == 'cross'
                    margin_type = "CROSS" if is_cross else "ISOLATED"
                    
                    print(f"  ℹ️  Position already exists for {coin}")
                    print(f"  📊 Current settings: {current_leverage}x {margin_type}")
                    
                    # Safety check: close if existing position is CROSS mode
                    if is_cross:
                        print(f"  ❌ Existing position is in CROSS mode!")
                        print(f"  🔒 SAFETY MEASURE: Auto-closing CROSS position before opening ISOLATED trade")
                        
                        # Get position details for closing
                        size_str = position_data.get('szi', '0')
                        position_size = abs(float(size_str))
                        is_long = float(size_str) > 0
                        direction = "LONG" if is_long else "SHORT"
                        entry_px = position_data.get('entryPx', '0')
                        unrealized_pnl = position_data.get('unrealizedPnl', '0')
                        
                        print(f"  📍 Closing {coin} {direction} {position_size} (Entry: ${entry_px}, PnL: ${unrealized_pnl})")
                        
                        # Close the CROSS position
                        close_result = self.close_position(coin, position_size, is_long)
                        
                        if not close_result or close_result.get('status') != 'ok':
                            print(f"  ❌ Failed to close CROSS position: {close_result}")
                            print(f"  ⛔ ABORTING - cannot proceed with CROSS position still open")
                            return None
                        
                        print(f"  ✅ CROSS position closed successfully")
                        print(f"  ⏭️  Proceeding to open new ISOLATED position...")
                        
                        # Now proceed with normal leverage configuration (position is gone)
                        print(f"  [1/4] Pre-configuring {coin} for ISOLATED {leverage}x...")
                        
                        # Get account state and verify margin
                        try:
                            user_state = self.info.user_state(self.account.address)
                            margin_summary = user_state.get('marginSummary', {})
                            account_value = float(margin_summary.get('accountValue', 0))
                            total_margin_used = float(margin_summary.get('totalMarginUsed', 0))
                            available_margin = account_value - total_margin_used
                            
                            # Calculate required margin for this position
                            position_value = size * entry_price
                            required_margin = position_value / leverage
                            
                            print(f"  💰 Margin check: Available=${available_margin:.2f} | Required=${required_margin:.2f}")
                            
                            if available_margin < required_margin * 1.1:  # 10% buffer
                                print(f"  ❌ Insufficient margin: need ${required_margin:.2f}, have ${available_margin:.2f}")
                                print(f"  ⛔ ABORTING - not enough margin for ISOLATED {leverage}x position")
                                return None
                            
                            print(f"  ✅ Sufficient margin available")
                            
                        except Exception as e:
                            print(f"  ⚠️  Could not verify margin (continuing anyway): {e}")
                        
                        # Now set ISOLATED mode
                        print(f"  🔍 DEBUG: Setting ISOLATED mode BEFORE position opens")
                        pre_lev_ok = self.set_leverage(coin, leverage)
                        if not pre_lev_ok:
                            print(f"  ❌ Could not pre-configure ISOLATED mode")
                            print(f"  ⛔ ABORTING - would open as CROSS (dangerous!)")
                            return None
                        print(f"  ✅ {coin} configured for ISOLATED mode")
                    else:
                        # Existing position is already ISOLATED - just use it
                        print(f"  ⏭️  Skipping leverage configuration, using existing settings")
                        
                        # Warn if leverage differs from intended
                        if str(current_leverage) != str(leverage):
                            print(f"  ⚠️  Note: Existing leverage ({current_leverage}x) differs from intended ({leverage}x)")
                            print(f"  ➡️  Will use existing {current_leverage}x for this trade")
                else:
                    # No existing position - proceed with normal leverage configuration
                    print(f"  [1/4] Pre-configuring {coin} for ISOLATED {leverage}x...")
                    
                    # Get account state and verify margin
                    try:
                        user_state = self.info.user_state(self.account.address)
                        margin_summary = user_state.get('marginSummary', {})
                        account_value = float(margin_summary.get('accountValue', 0))
                        total_margin_used = float(margin_summary.get('totalMarginUsed', 0))
                        available_margin = account_value - total_margin_used
                        
                        # Calculate required margin for this position
                        position_value = size * entry_price
                        required_margin = position_value / leverage
                        
                        print(f"  💰 Margin check: Available=${available_margin:.2f} | Required=${required_margin:.2f}")
                        
                        if available_margin < required_margin * 1.1:  # 10% buffer
                            print(f"  ❌ Insufficient margin: need ${required_margin:.2f}, have ${available_margin:.2f}")
                            print(f"  ⛔ ABORTING - not enough margin for ISOLATED {leverage}x position")
                            return None
                        
                        print(f"  ✅ Sufficient margin available")
                        
                    except Exception as e:
                        print(f"  ⚠️  Could not verify margin (continuing anyway): {e}")
                    
                    # Now set ISOLATED mode
                    print(f"  🔍 DEBUG: Setting ISOLATED mode BEFORE position opens")
                    pre_lev_ok = self.set_leverage(coin, leverage)
                    if not pre_lev_ok:
                        print(f"  ❌ Could not pre-configure ISOLATED mode")
                        print(f"  ⛔ ABORTING - would open as CROSS (dangerous!)")
                        return None
                    print(f"  ✅ {coin} configured for ISOLATED mode")

            # Step 4: Submit MARKET ORDER
            print(f"  [2/4] Opening position...")
            position_result = self.exchange.order(**market_order)

            if not (position_result and position_result.get('status') == 'ok'):
                print(f"❌ Position open failed: {position_result}")
                return None

            # Extract order ID
            position_order_id = None
            if 'response' in position_result and 'data' in position_result['response']:
                data = position_result['response']['data']
                if 'statuses' in data and len(data['statuses']) > 0:
                    position_order_id = self._extract_oid(data['statuses'][0])

            print(f"  ✅ Position opened (Order ID: \033[38;5;208m{position_order_id}\033[0m)")

            # Step 5: IMMEDIATE SL PLACEMENT (No waiting)
            # Use the pre-calculated SL price and size
            print(f"  [3/4] Setting exchange SL immediately...")
            print(f"  Target SL: ${sl_price:,.6f} (based on entry ${entry_price:,.6f})")
            
            # Use the already prepared sl_order
            sl_result = self.exchange.order(**sl_order)
            sl_ok = sl_result and sl_result.get('status') == 'ok'

            # Extract SL ID and verify
            sl_order_id = None
            if sl_ok:
                response_data = sl_result.get('response', {}).get('data', {})
                statuses = response_data.get('statuses', [])
                if statuses:
                    for status in statuses:
                        if 'error' in status:
                            print(f"  ⚠️ SL order error: {status['error']}")
                            sl_ok = False
                            break
                        else:
                            sl_order_id = self._extract_oid(status)

            if not sl_ok:
                print(f"❌ CRITICAL: Position opened but SL FAILED!")
                print(f"  SL Result: {sl_result}")
                print(f"  Attempting emergency close...")
                emergency_close = self.market_close(coin, size)
                if emergency_close:
                    print(f"  ✅ Position closed (SL failed)")
                else:
                    print(f"  ❌ EMERGENCY: Cannot close position! Manual close required!")
                return None

            # Verify SL order was actually placed (with retry)
            print(f"  [5/5] Verifying SL order placement...")
            sl_verified = False
            max_retries = 3
            
            for attempt in range(max_retries):
                time.sleep(0.5)  # Wait for order to register
                
                if self.verify_stop_loss_order(coin, sl_order_id):
                    sl_verified = True
                    print(f"  ✅ SL order verified on exchange")
                    break
                else:
                    if attempt < max_retries - 1:
                        print(f"  ⚠️ SL verification failed (attempt {attempt + 1}/{max_retries}), retrying...")
                        # Retry placing SL
                        sl_result = self.exchange.order(**sl_order)
                        if sl_result and sl_result.get('status') == 'ok':
                            response_data = sl_result.get('response', {}).get('data', {})
                            statuses = response_data.get('statuses', [])
                            if statuses:
                                new_oid = self._extract_oid(statuses[0])
                                if new_oid is not None:
                                    sl_order_id = new_oid
            
            if not sl_verified:
                print(f"❌ CRITICAL: Could not verify SL order after {max_retries} attempts!")
                print(f"  Force closing position for safety...")
                # FIX: `actual_size`/`actual_position` were never defined in this scope —
                # this branch (SL unverifiable after retries) would raise NameError and
                # leave an UNPROTECTED open position. Close the full opened size, matching
                # the SL-failed branch above (line 604).
                emergency_close = self.market_close(coin, size)
                if emergency_close:
                    print(f"  ✅ Position closed (SL unverified)")
                else:
                    print(f"  ❌ EMERGENCY: Cannot close position! Manual intervention required!")
                return None

            print(f"  ✅ Exchange SL set at ${sl_price:,.2f} (Order ID: \033[38;5;208m{sl_order_id}\033[0m)")
            print(f"✅ Position opened with VERIFIED exchange SL")

            # Attach order IDs to result
            position_result['position_order_id'] = position_order_id
            position_result['sl_order_id'] = sl_order_id
            return position_result

        except Exception as e:
            error_type = type(e).__name__
            error_msg = str(e)
            
            print(f"❌ Error placing {coin} order:")
            print(f"   Type: {error_type}")
            print(f"   Message: {error_msg}")
            
            # Log to file for debugging
            import traceback
            try:
                log_path = Path("data/live_trading_errors.log")
                with open(log_path, 'a') as f:
                    from datetime import datetime
                    f.write(f"\n[{datetime.now()}] {coin} ORDER ERROR\n")
                    f.write(f"Error: {error_type}: {error_msg}\n")
                    f.write(f"Traceback:\n{traceback.format_exc()}\n")
            except Exception as log_err:
                print(f"⚠️  Could not write to error log: {log_err}")

            import traceback
            traceback.print_exc()
            return None

    def close_position(
        self,
        coin: str,
        size: float,
        is_long: bool
    ) -> Optional[Dict]:
        """
        Close a position (market order with reduce_only=True)

        Args:
            coin: Coin symbol
            size: Position size to close (positive number)
            is_long: True if closing a LONG, False if closing SHORT

        Returns:
            Order result dict or None if failed
        """
        try:
            # Get current prices
            ask, bid = self.get_ask_bid(coin)

            if ask == 0.0 or bid == 0.0:
                print(f"❌ Invalid prices for {coin}")
                return None

            # To close a LONG, we SELL. To close a SHORT, we BUY.
            is_buy = not is_long

            # Calculate aggressive price
            if is_buy:
                limit_price = ask * 1.001  # Buy above ask
            else:
                limit_price = bid * 0.999  # Sell below bid

            # Round price
            if coin == 'BTC':
                limit_price = round(limit_price)
            else:
                limit_price = round(limit_price, 1)

            # Round size
            sz_decimals = self.get_sz_decimals(coin)
            size = round(abs(size), sz_decimals)  # Ensure positive

            print(f"\n🔴 CLOSING POSITION")
            print(f"   {'LONG' if is_long else 'SHORT'} {size} {coin} @ ${limit_price:,.2f}")

            # Use market order with reduce_only for guaranteed fill
            # Market orders on Hyperliquid are executed as aggressive limit orders
            order_result = self.exchange.market_close(coin, size)

            print(f"   Result: {order_result}")

            # Check if order actually filled
            if order_result and order_result.get('status') == 'ok':
                response_data = order_result.get('response', {}).get('data', {})
                statuses = response_data.get('statuses', [])

                # Check if any status has 'filled' key
                filled = any('filled' in status for status in statuses)

                if filled:
                    print(f"✅ Position closed successfully!")
                    return order_result
                else:
                    # Check for errors
                    errors = [status.get('error') for status in statuses if 'error' in status]
                    print(f"⚠️  Close failed: {errors}")
                    return None
            else:
                print(f"⚠️  Close may have failed: {order_result}")
                return order_result

        except Exception as e:
            print(f"❌ Error closing position: {e}")
            import traceback
            traceback.print_exc()
            return None

    def get_user_state(self) -> Dict:
        """Fetch the full clearinghouse user_state (positions + margin) in ONE call.

        Single source of truth for both position reconciliation and account
        value, so one request per cycle serves every open position plus the
        balance — instead of one `user_state` call per position plus separate
        account-value calls (the redundancy that produced the 429 storm).

        RAISES on API error (e.g. HTTP 429) — it deliberately does NOT mask a
        failed read as an empty result. A rate-limited read is otherwise
        indistinguishable from "no positions", and the caller would book a
        phantom close for a position that is still open. See parse_position.
        """
        return self.info.user_state(self.vault_address)

    @staticmethod
    def parse_position(user_state: Dict, coin: str) -> Optional[Dict]:
        """Extract `coin`'s open position from an ALREADY-FETCHED user_state.

        Returns the position dict, or None when the coin genuinely has no open
        position. Because the snapshot was fetched successfully, None here is
        authoritative ("flat") — unlike a swallowed API error.
        """
        for position in user_state.get("assetPositions", []):
            pos = position.get("position", {})
            if pos.get("coin") == coin:
                size = float(pos.get("szi", 0))
                if size == 0:
                    continue
                return {
                    'coin': coin,
                    'size': abs(size),
                    'direction': 'LONG' if size > 0 else 'SHORT',
                    'entry_price': float(pos.get("entryPx", 0)),
                    'unrealized_pnl': float(pos.get("unrealizedPnl", 0)),
                    'leverage': pos.get("leverage", {}).get("value", 1),
                    'liquidation_px': float(pos.get("liquidationPx", 0)),
                    'margin_used': float(pos.get("marginUsed", 0)),
                    'position_value': float(pos.get("positionValue", 0))
                }
        return None  # No position found (authoritative — snapshot succeeded)

    @staticmethod
    def parse_account_value(user_state: Dict) -> Dict[str, float]:
        """Extract account/margin summary from an ALREADY-FETCHED user_state."""
        margin_summary = user_state.get("marginSummary", {})
        return {
            'account_value': float(margin_summary.get("accountValue", 0)),
            'total_margin_used': float(margin_summary.get("totalMarginUsed", 0)),
            'total_ntl_pos': float(margin_summary.get("totalNtlPos", 0)),
            'total_raw_usd': float(margin_summary.get("totalRawUsd", 0)),
            'withdrawable': float(margin_summary.get("withdrawable", 0))
        }

    def get_position(self, coin: str) -> Optional[Dict]:
        """
        Get current position for a coin.

        Returns:
            Position dict (coin, size, direction, entry_price, unrealized_pnl, …),
            or None when there is genuinely no open position.

        RAISES on API error (429/network) instead of returning None — callers
        that must stay safe under rate limits MUST catch the exception and keep
        the position tracked rather than assume it closed (see _execute_open /
        _execute_close / sync_positions_with_exchange).
        """
        return self.parse_position(self.get_user_state(), coin)

    def get_account_value(self) -> Dict[str, float]:
        """
        Get current account value and margin info.

        Returns zeros on error (legacy callers rely on a dict). The hot
        per-cycle path should instead use parse_account_value(get_user_state())
        so a single snapshot serves both positions and account value. The
        zeros are an error sentinel — _apply_account_value refuses to overwrite
        a known-good balance with them.
        """
        try:
            return self.parse_account_value(self.get_user_state())
        except Exception as e:
            print(f"⚠️  Error getting account value: {e}")
            return {
                'account_value': 0.0,
                'total_margin_used': 0.0,
                'total_ntl_pos': 0.0,
                'total_raw_usd': 0.0,
                'withdrawable': 0.0
            }

    def place_stop_loss_order(
        self,
        coin: str,
        size: float,
        trigger_price: float,
        is_long: bool
    ) -> Optional[Dict]:
        """
        Place a stop loss trigger order on the exchange

        Args:
            coin: Coin symbol
            size: Position size (positive number)
            trigger_price: Price at which stop loss triggers
            is_long: True if protecting a LONG position, False for SHORT

        Returns:
            Order result dict or None if failed
        """
        try:
            # Round trigger price appropriately
            if coin == 'BTC':
                trigger_price = round(trigger_price)
            else:
                trigger_price = round(trigger_price, 5)

            # Round size
            sz_decimals = self.get_sz_decimals(coin)
            size = round(abs(size), sz_decimals)

            # To close a LONG, we SELL at stop. To close a SHORT, we BUY at stop.
            is_buy = not is_long

            print(f"  🛡️ Exchange SL: {coin} @ ${trigger_price:,.2f}")

            # Place trigger stop loss order
            order_result = self.exchange.order(
                name=coin,
                is_buy=is_buy,
                sz=size,
                limit_px=trigger_price,
                order_type={"trigger": {"triggerPx": str(trigger_price), "isMarket": True, "tpsl": "sl"}},
                reduce_only=True
            )

            if order_result and order_result.get('status') == 'ok':
                return order_result
            else:
                print(f"  ⚠️ Exchange SL failed: {order_result}")
                return order_result

        except Exception as e:
            print(f"  ⚠️ Exchange SL error: {type(e).__name__}")
            return None

    def get_open_orders(self, coin: Optional[str] = None) -> list:
        """
        Get all open orders from exchange
        
        Args:
            coin: Filter by specific coin, or None for all coins
            
        Returns:
            List of open order dicts
        """
        try:
            # Open orders live on a dedicated endpoint, NOT inside user_state's
            # assetPositions (which has no 'orders' field). frontend_open_orders
            # returns the rich shape we need: orderType, triggerPx, isTrigger,
            # isPositionTpsl. The old assetPositions path always returned [],
            # so SL verification could never succeed.
            raw_orders = self.info.frontend_open_orders(self.vault_address)

            all_orders = []
            for order in raw_orders:
                asset_coin = order.get('coin', '')
                if coin is not None and asset_coin != coin:
                    continue
                all_orders.append({
                    'coin': asset_coin,
                    'oid': order.get('oid'),
                    'side': order.get('side'),
                    'sz': order.get('sz'),
                    'limitPx': order.get('limitPx'),
                    'orderType': order.get('orderType'),
                    'timestamp': order.get('timestamp'),
                    'triggerPx': order.get('triggerPx'),
                    'isTrigger': order.get('isTrigger', False),
                    'isPositionTpsl': order.get('isPositionTpsl', False),
                })

            return all_orders

        except Exception as e:
            print(f"⚠️  Error getting open orders: {e}")
            return []
    
    def verify_stop_loss_order(self, coin: str, order_id: str) -> bool:
        """
        Verify that a stop loss order exists and is active on the exchange
        
        Args:
            coin: Coin symbol
            order_id: Order ID to verify
            
        Returns:
            True if SL order exists and is active, False otherwise
        """
        try:
            # Get all open orders for this coin
            orders = self.get_open_orders(coin)
            
            # Look for the specific order ID
            for order in orders:
                if order.get('oid') == order_id:
                    # Verify it's a stop/trigger order. frontend_open_orders
                    # reports orderType as a string like "Stop Market" and sets
                    # isTrigger; position TP/SL also sets isPositionTpsl.
                    order_type = str(order.get('orderType', '')).lower()
                    if (order.get('isTrigger')
                            or order.get('isPositionTpsl')
                            or 'trigger' in order_type
                            or 'stop' in order_type):
                        return True

            # Order not found
            return False
            
        except Exception as e:
            print(f"⚠️  Error verifying SL order: {e}")
            return False

    def cancel_all_orders(self, coin: Optional[str] = None) -> bool:
        """
        Cancel all open orders (or for specific coin)

        Args:
            coin: Specific coin to cancel orders for, or None for all

        Returns:
            True if successful
        """
        try:
            print(f"🛑 Cancelling all orders{' for ' + coin if coin else ''}...")

            # The SDK has no cancel_all_orders; enumerate open orders and cancel
            # each by (coin, oid). get_open_orders() already filters by coin and
            # uses frontend_open_orders under the hood.
            orders = self.get_open_orders(coin)
            if not orders:
                print("   No open orders to cancel")
                return True

            ok = True
            for o in orders:
                o_coin, oid = o.get('coin'), o.get('oid')
                if not o_coin or oid is None:
                    continue
                try:
                    result = self.exchange.cancel(o_coin, oid)
                    status = result.get('status') if isinstance(result, dict) else result
                    print(f"   Cancelled {o_coin} oid {oid}: {status}")
                    if status != 'ok':
                        ok = False
                except Exception as e:
                    print(f"   ⚠️ Failed to cancel {o_coin} oid {oid}: {e}")
                    ok = False

            return ok

        except Exception as e:
            print(f"❌ Error cancelling orders: {e}")
            return False


def test_connection():
    """Test Hyperliquid connection"""
    print("_" * 60)
    print("🧪 Testing Hyperliquid Live Connection")
    print("_" * 60)

    try:
        hl = HyperliquidLive()

        print(f"\n✅ Connection successful!")
        print(f"   API Wallet (signs): {hl.account.address}")
        print(f"   Trading Account (holds funds): {hl.vault_address}")

        # Test account value
        account = hl.get_account_value()
        print(f"\n💰 Account Value: ${account['account_value']:,.2f}")
        print(f"   Margin Used: ${account['total_margin_used']:,.2f}")
        print(f"   Withdrawable: ${account['withdrawable']:,.2f}")

        # Test price fetch
        print(f"\n📊 BTC Prices:")
        ask, bid = hl.get_ask_bid('BTC')
        print(f"   Ask: ${ask:,.0f}")
        print(f"   Bid: ${bid:,.0f}")

        print(f"\n✅ All tests passed!")

    except Exception as e:
        print(f"\n❌ Test failed: {e}")
        import traceback
        traceback.print_exc()


if __name__ == "__main__":
    test_connection()
