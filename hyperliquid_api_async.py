#!/usr/bin/env python3
"""
Async Hyperliquid API wrapper for parallel wallet polling
Provides 2-3x faster wallet polling by making API calls concurrently
"""

import aiohttp
import asyncio
import time
from typing import List, Dict, Optional
from collections import deque

# Default API settings
DEFAULT_API_TIMEOUT = 10
DEFAULT_API_RETRIES = 3
DEFAULT_API_RETRY_DELAY = 1.0


class AsyncRateLimiter:
    """Async-safe rate limiter to prevent API throttling"""
    
    def __init__(self, max_calls: int, period: float):
        """
        Args:
            max_calls: Maximum number of calls allowed in period
            period: Time period in seconds
        """
        self.max_calls = max_calls
        self.period = period
        self.calls = deque()
        self.lock = asyncio.Lock()
    
    async def wait_if_needed(self):
        """Wait if rate limit would be exceeded"""
        async with self.lock:
            now = time.time()
            
            # Remove calls outside the time window
            while self.calls and self.calls[0] < now - self.period:
                self.calls.popleft()
            
            # If at limit, wait until oldest call expires
            if len(self.calls) >= self.max_calls:
                sleep_time = self.period - (now - self.calls[0])
                if sleep_time > 0:
                    await asyncio.sleep(sleep_time)
                    # Remove expired call
                    self.calls.popleft()
            
            # Record this call
            self.calls.append(time.time())


class HyperliquidAPIAsync:
    """Async wrapper for Hyperliquid API - enables parallel polling
    
    Can be used as an async context manager:
        async with HyperliquidAPIAsync() as api:
            positions = await api.get_wallet_positions(address)
    """

    BASE_URL = "https://api.hyperliquid.xyz/info"

    def __init__(self, timeout=DEFAULT_API_TIMEOUT, retries=DEFAULT_API_RETRIES, 
                 retry_delay=DEFAULT_API_RETRY_DELAY, rate_limit_calls=50, rate_limit_period=1.0):
        """
        Args:
            timeout: Request timeout in seconds
            retries: Number of retry attempts
            retry_delay: Delay between retries
            rate_limit_calls: Max API calls per period (increased for async - 50 vs 20)
            rate_limit_period: Rate limit window in seconds
        """
        self.timeout = timeout
        self.retries = retries
        self.retry_delay = retry_delay
        self.rate_limiter = AsyncRateLimiter(rate_limit_calls, rate_limit_period)
        self.session = None

    async def __aenter__(self):
        """Async context manager entry"""
        await self._ensure_session()
        return self

    async def __aexit__(self, exc_type, exc_val, exc_tb):
        """Async context manager exit - ensures cleanup"""
        await self.close()
        return False

    async def _ensure_session(self):
        """Create session if it doesn't exist"""
        if self.session is None:
            # Use connector with proper timeout and connection limits
            connector = aiohttp.TCPConnector(
                limit=100,  # Max concurrent connections
                limit_per_host=20,  # Max per host
                ttl_dns_cache=300,  # DNS cache TTL
                force_close=True  # Ensure connections close properly
            )
            timeout = aiohttp.ClientTimeout(total=self.timeout)
            self.session = aiohttp.ClientSession(
                connector=connector,
                timeout=timeout
            )

    async def close(self):
        """Close the aiohttp session gracefully"""
        if self.session:
            await self.session.close()
            # Give time for connections to close cleanly
            await asyncio.sleep(0.25)
            self.session = None

    async def _post(self, payload: dict, retries: int = None) -> Optional[dict]:
        """Make async POST request to Hyperliquid API with retries and rate limiting"""
        if retries is None:
            retries = self.retries
        
        await self._ensure_session()
        
        for attempt in range(retries):
            try:
                # Apply rate limiting
                await self.rate_limiter.wait_if_needed()
                
                async with self.session.post(
                    self.BASE_URL,
                    json=payload,
                    timeout=aiohttp.ClientTimeout(total=self.timeout)
                ) as response:
                    if response.status == 200:
                        return await response.json()
                    else:
                        error_text = await response.text()
                        if attempt < retries - 1:
                            await asyncio.sleep(self.retry_delay)
                            continue
                        return None
                        
            except asyncio.TimeoutError:
                if attempt < retries - 1:
                    await asyncio.sleep(self.retry_delay)
                    continue
                return None
            except Exception:
                if attempt < retries - 1:
                    await asyncio.sleep(self.retry_delay)
                    continue
                return None
        
        return None

    async def get_user_state(self, address: str) -> Optional[dict]:
        """
        Get user state (account value, positions, margin)
        
        Args:
            address: Wallet address
            
        Returns:
            User state dict or None if error
        """
        payload = {
            "type": "clearinghouseState",
            "user": address
        }
        return await self._post(payload)

    async def get_open_positions(self, address: str) -> Optional[List[dict]]:
        """
        Get all open positions for a wallet.

        Returns:
            list of position dicts — wallet has these positions (possibly empty []).
            None — fetch failed (timeout / 5xx / connection error). Callers MUST
            treat None as "unknown for this cycle" and not as "wallet closed
            everything", or a single HL hiccup will flush the entire copy book.

        Position dict keys: coin, direction, size, entry_price, leverage,
        position_value, margin_type.
        """
        user_state = await self.get_user_state(address)

        # Distinguish API failure from genuine "no positions". _post returns
        # None on transient error; an authentic empty response is `{}` or
        # a dict without `assetPositions`. Only the former should signal
        # uncertainty upstream.
        if user_state is None:
            return None
        if 'assetPositions' not in user_state:
            return []
        
        positions = []
        for asset_pos in user_state['assetPositions']:
            position = asset_pos.get('position', {})
            
            # Skip if no position
            if not position or 'coin' not in position:
                continue
            
            coin = position['coin']
            szi = float(position.get('szi', 0))
            
            # Skip if position size is 0
            if szi == 0:
                continue
            
            # Determine direction
            direction = "LONG" if szi > 0 else "SHORT"
            size = abs(szi)
            
            entry_price = float(position.get('entryPx', 0))
            leverage_raw = position.get('leverage', {})

            # Handle leverage format
            if isinstance(leverage_raw, dict):
                leverage = float(leverage_raw.get('value', 1))
                margin_type = str(leverage_raw.get('type', '')).lower()
            else:
                leverage = float(leverage_raw) if leverage_raw else 1
                margin_type = ''

            # Calculate position value
            position_value = size * entry_price

            positions.append({
                'coin': coin,
                'direction': direction,
                'size': size,
                'entry_price': entry_price,
                'leverage': leverage,
                'margin_type': margin_type,
                'position_value': position_value
            })
        
        return positions

    async def get_wallet_positions_batch(self, addresses: List[str]) -> Dict[str, Optional[List[dict]]]:
        """
        Get positions for multiple wallets in parallel.

        Returns:
            Dict mapping address to either:
              list — authoritative position list (possibly []).
              None — fetch failed for this wallet (exception or _post returned None).
                     Callers MUST treat None as "skip this wallet this cycle";
                     interpreting None as [] caused mass spurious closes when HL
                     returned 429/5xx (see P0 #3 in new_improvment.md).
        """
        tasks = [self.get_open_positions(addr) for addr in addresses]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        wallet_positions: Dict[str, Optional[List[dict]]] = {}
        for addr, result in zip(addresses, results):
            if isinstance(result, Exception):
                wallet_positions[addr] = None  # was [] — caused spurious mass close
            else:
                wallet_positions[addr] = result  # may itself be None on _post failure

        return wallet_positions

    async def get_user_states_batch(self, addresses: List[str]) -> Dict[str, Optional[dict]]:
        """
        Get user states for multiple wallets in parallel
        
        Args:
            addresses: List of wallet addresses
            
        Returns:
            Dict mapping address to user state
        """
        # Create tasks for all wallets
        tasks = [self.get_user_state(addr) for addr in addresses]
        
        # Execute all requests in parallel
        results = await asyncio.gather(*tasks, return_exceptions=True)
        
        # Map results back to addresses
        user_states = {}
        for addr, result in zip(addresses, results):
            if isinstance(result, Exception):
                user_states[addr] = None
            else:
                user_states[addr] = result
        
        return user_states


# Convenience function for synchronous code
def run_async_batch_polling(api: HyperliquidAPIAsync, addresses: List[str]) -> Dict[str, List[dict]]:
    """
    Helper function to run async batch polling from synchronous code
    
    Args:
        api: HyperliquidAPIAsync instance
        addresses: List of wallet addresses
        
    Returns:
        Dict mapping address to list of positions
    """
    try:
        loop = asyncio.get_event_loop()
    except RuntimeError:
        loop = asyncio.new_event_loop()
        asyncio.set_event_loop(loop)
    
    try:
        result = loop.run_until_complete(api.get_wallet_positions_batch(addresses))
        return result
    finally:
        # Don't close the loop if it was already running
        pass
