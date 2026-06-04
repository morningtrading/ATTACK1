#!/usr/bin/env python3
"""
Hyperliquid API wrapper for querying wallet positions and trades
API Documentation: https://hyperliquid.gitbook.io/hyperliquid-docs/for-developers/api
"""

import requests
import time
from typing import List, Dict, Optional
from collections import deque

# Default API settings (can be overridden in config)
DEFAULT_API_TIMEOUT = 10
DEFAULT_API_RETRIES = 3
DEFAULT_API_RETRY_DELAY = 1.0

class RateLimiter:
    """Simple rate limiter to prevent API throttling"""
    
    def __init__(self, max_calls: int, period: float):
        """
        Args:
            max_calls: Maximum number of calls allowed in period
            period: Time period in seconds
        """
        self.max_calls = max_calls
        self.period = period
        self.calls = deque()
    
    def wait_if_needed(self):
        """Wait if rate limit would be exceeded"""
        now = time.time()
        
        # Remove calls outside the time window
        while self.calls and self.calls[0] < now - self.period:
            self.calls.popleft()
        
        # If at limit, wait until oldest call expires
        if len(self.calls) >= self.max_calls:
            sleep_time = self.period - (now - self.calls[0])
            if sleep_time > 0:
                time.sleep(sleep_time)
                # Remove expired call
                self.calls.popleft()
        
        # Record this call
        self.calls.append(time.time())

class HyperliquidAPI:
    """Wrapper for Hyperliquid API"""

    BASE_URL = "https://api.hyperliquid.xyz/info"

    def __init__(self, timeout=DEFAULT_API_TIMEOUT, retries=DEFAULT_API_RETRIES, 
                 retry_delay=DEFAULT_API_RETRY_DELAY, rate_limit_calls=20, rate_limit_period=1.0):
        self.session = requests.Session()
        self.timeout = timeout
        self.retries = retries
        self.retry_delay = retry_delay
        self.rate_limiter = RateLimiter(rate_limit_calls, rate_limit_period)

    def _post(self, payload: dict, retries: int = None) -> Optional[dict]:
        """Make POST request to Hyperliquid API with retries and rate limiting"""
        if retries is None:
            retries = self.retries
        
        # Apply rate limiting
        self.rate_limiter.wait_if_needed()
            
        for attempt in range(retries):
            try:
                response = self.session.post(
                    self.BASE_URL,
                    json=payload,
                    timeout=self.timeout
                )

                if response.status_code == 200:
                    return response.json()
                else:
                    print(f"  ⚠️ API error {response.status_code}: {response.text}")

            except Exception as e:
                print(f"  ⚠️ Request failed (attempt {attempt+1}/{retries}): {str(e)}")

            if attempt < retries - 1:
                time.sleep(self.retry_delay)

        return None

    def get_user_state(self, address: str) -> Optional[dict]:
        """
        Get user account state including open positions

        Returns:
            {
                "assetPositions": [
                    {
                        "position": {
                            "coin": "BTC",
                            "szi": "0.1",  # Size (positive = long, negative = short)
                            "leverage": {
                                "type": "cross",
                                "value": 10
                            },
                            "entryPx": "50000.0",
                            "positionValue": "5000.0",
                            "unrealizedPnl": "100.0"
                        }
                    }
                ],
                "marginSummary": {
                    "accountValue": "10000.0",
                    "totalMarginUsed": "500.0"
                }
            }
        """
        payload = {
            "type": "clearinghouseState",
            "user": address
        }

        return self._post(payload)

    def get_user_fills(self, address: str) -> Optional[List[dict]]:
        """
        Get recent fills (trades) for a user

        Returns list of fills:
            [
                {
                    "coin": "BTC",
                    "px": "50000.0",
                    "sz": "0.1",
                    "side": "B",  # "B" = buy, "A" = sell
                    "time": 1234567890000,
                    "fee": "0.5"
                }
            ]
        """
        payload = {
            "type": "userFills",
            "user": address
        }

        return self._post(payload)

    def get_open_positions(self, address: str) -> Optional[List[Dict]]:
        """
        Get list of open positions for a wallet.

        Returns:
            list — wallet has these positions (possibly empty []).
            None — fetch failed (timeout / 5xx / connection error). Callers MUST
            treat None as "unknown for this cycle" and NOT as "wallet closed
            everything", or a single HL hiccup will flush the entire copy book
            (P0 #3 in new_improvment.md, fired live on 2026-05-15).

        Position dict keys: coin, size, direction, leverage, margin_type,
        entry_price, position_value, unrealized_pnl.
        """
        state = self.get_user_state(address)

        # Distinguish API failure from genuine empty response. get_user_state
        # returns None on transient errors; an authentic "no positions" response
        # is a dict that lacks `assetPositions`.
        if state is None:
            return None
        if "assetPositions" not in state:
            return []

        positions = []

        for asset_pos in state["assetPositions"]:
            if "position" not in asset_pos:
                continue

            pos = asset_pos["position"]

            size = float(pos.get("szi", 0))
            if size == 0:
                continue

            direction = "LONG" if size > 0 else "SHORT"

            leverage_info = pos.get("leverage", {})
            leverage = float(leverage_info.get("value", 1))
            margin_type = str(leverage_info.get("type", "")).lower()

            entry_price = float(pos.get("entryPx", 0))
            # Unleveraged notional. HL also exposes a leveraged positionValue; not used here.
            position_value = abs(size) * entry_price
            unrealized_pnl = float(pos.get("unrealizedPnl", 0))

            positions.append({
                "coin": pos.get("coin", "UNKNOWN"),
                "size": abs(size),
                "direction": direction,
                "leverage": leverage,
                "margin_type": margin_type,
                "entry_price": entry_price,
                "position_value": position_value,
                "unrealized_pnl": unrealized_pnl,
            })

        return positions

    def get_current_price(self, coin: str) -> Optional[float]:
        """Get current mark price for a coin"""
        payload = {
            "type": "allMids"
        }

        result = self._post(payload)

        if result:
            # Result is a dict like {"BTC": "50000.0", "ETH": "3000.0"}
            if coin in result:
                return float(result[coin])

        return None


# Hyperliquid's global stats endpoint (separate host from the per-user /info
# endpoint above). Returns ~35K rows with per-window PnL/ROI/volume snapshots.
# Module-level function — not on HyperliquidAPI because it's not user-scoped
# and uses a different host (no auth, no rate limiter needed in practice).
_LEADERBOARD_URL = "https://stats-data.hyperliquid.xyz/Mainnet/leaderboard"


def fetch_leaderboard(timeout: int = 20) -> List[dict]:
    """Fetch the full Hyperliquid global leaderboard. Returns leaderboardRows."""
    r = requests.get(_LEADERBOARD_URL, timeout=timeout)
    r.raise_for_status()
    return r.json().get("leaderboardRows", [])


def test_api():
    """Test the API with a known address"""
    print("🧪 Testing Hyperliquid API")
    print("="*80)

    api = HyperliquidAPI()

    # Test with one of our tracked wallets
    test_address = "0xfd97600ac44b3c4e20ac1a5f23e3b18d10fa5912"

    print(f"\n📍 Testing with address: {test_address}\n")

    # Get user state
    print("1. Getting user state...")
    state = api.get_user_state(test_address)

    if state:
        print("  ✓ User state retrieved")

        # Show account value
        if "marginSummary" in state:
            margin = state["marginSummary"]
            account_value = margin.get("accountValue", "N/A")
            print(f"  Account Value: ${account_value}")
    else:
        print("  ❌ Failed to get user state")

    # Get open positions
    print("\n2. Getting open positions...")
    positions = api.get_open_positions(test_address)

    if positions:
        print(f"  ✓ Found {len(positions)} open position(s):")
        for pos in positions:
            print(f"\n  {pos['coin']}:")
            print(f"    Direction: {pos['direction']}")
            print(f"    Size: {pos['size']}")
            print(f"    Leverage: {pos['leverage']}x")
            print(f"    Entry: ${pos['entry_price']:,.2f}")
            print(f"    Value: ${pos['position_value']:,.2f}")
            print(f"    PnL: ${pos['unrealized_pnl']:,.2f}")
    else:
        print("  ℹ️  No open positions")

    # Get recent fills
    print("\n3. Getting recent trades...")
    fills = api.get_user_fills(test_address)

    if fills:
        print(f"  ✓ Found {len(fills)} recent trade(s)")
        for i, fill in enumerate(fills[:3], 1):  # Show first 3
            side = "BUY" if fill.get("side") == "B" else "SELL"
            print(f"\n  Trade {i}:")
            print(f"    Coin: {fill.get('coin')}")
            print(f"    Side: {side}")
            print(f"    Size: {fill.get('sz')}")
            print(f"    Price: ${fill.get('px')}")
    else:
        print("  ℹ️  No recent trades")

    print("\n" + "="*80)
    print("✅ API test complete")


if __name__ == "__main__":
    test_api()
