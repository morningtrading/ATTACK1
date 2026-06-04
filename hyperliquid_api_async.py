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


def parse_positions(user_state: Optional[dict]) -> Optional[List[dict]]:
    """Parse open positions out of a raw clearinghouseState response.

    Objective: turn one already-fetched clearinghouseState into the bot's position
    list WITHOUT making any network call, so a single fetch can feed both the
    position list and the account-value read (eliminating the old double-fetch).
    Rationale: positions and marginSummary.accountValue live in the SAME response;
    fetching it twice per wallet per cycle doubled API volume for no gain.
    Dependencies: none (pure function) — safe to unit-test in isolation.
    Expected output (P0 #3 contract — DO NOT change):
      * None  -> fetch failed upstream (transient timeout/5xx). Callers MUST treat
                 as "unknown this cycle", never as "wallet closed everything", or a
                 single HL hiccup flushes the whole copy book.
      * []    -> authentic empty / no assetPositions (wallet genuinely flat).
      * [..]  -> populated position dicts (coin, direction, size, entry_price,
                 leverage, margin_type, position_value).
    How to test: parse_positions(None) is None; parse_positions({}) == [];
    parse_positions({'assetPositions': [...]}) returns parsed list.
    """
    # Distinguish API failure (None) from genuine "no positions" ({} / no key).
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


def account_value_from_state(user_state: Optional[dict]) -> float:
    """Extract marginSummary.accountValue from a clearinghouseState response.

    Objective: read account value from the same state object parse_positions used,
    so no second API call is needed. Returns 0.0 when the field is absent or the
    fetch failed (None) — matching the previous inline behaviour in poll_once.
    How to test: account_value_from_state(None) == 0.0;
    account_value_from_state({'marginSummary': {'accountValue': '5'}}) == 5.0.
    """
    if user_state and 'marginSummary' in user_state:
        return float(user_state['marginSummary'].get('accountValue', 0))
    return 0.0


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
        """Wait if rate limit would be exceeded.

        Objective: pace calls to <= max_calls per period without serializing the
        whole parallel gather behind a single sleeper.
        Rationale: the previous version held self.lock across `await asyncio.sleep`,
        so when one coroutine hit the limit every other concurrent caller blocked on
        the lock — collapsing the asyncio.gather parallelism that the batch polling
        relies on. We now compute the needed wait *under* the lock, release it, sleep,
        then loop to re-acquire and re-check (sliding-window token bucket).
        Dependencies: self.lock (asyncio.Lock), self.calls (deque of timestamps),
        self.max_calls, self.period.
        Expected output: returns once a call slot is reserved (timestamp appended).
        How to test: fire N > max_calls coroutines concurrently; all should complete
        and total wall-clock >= (N // max_calls - 1) * period, with the lock never
        held during sleep (verified by concurrent progress).
        """
        while True:
            async with self.lock:
                now = time.time()

                # Drop timestamps outside the sliding window.
                while self.calls and self.calls[0] < now - self.period:
                    self.calls.popleft()

                # Slot available: reserve it and return while holding the lock.
                if len(self.calls) < self.max_calls:
                    self.calls.append(now)
                    return

                # At the limit: compute how long until the oldest call exits the window.
                sleep_time = self.period - (now - self.calls[0])

            # Lock released before sleeping so other callers can make progress.
            if sleep_time > 0:
                await asyncio.sleep(sleep_time)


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
            # Use connector with proper timeout and connection limits.
            # Objective: reuse pooled keep-alive connections across the ~151 calls
            # made every poll cycle.
            # Rationale: force_close=True (removed) tore down the TCP+TLS connection
            # after every request, forcing a full handshake per call — the dominant
            # cost of the 14s poll (151 wallets, ~21 calls/s, well under the rate
            # limit, so latency- not throughput-bound). keepalive_timeout lets idle
            # sockets be reused between cycles without going stale.
            # How to test: compare bot_status.json last_poll_duration before/after;
            # watch for stale-socket errors (fall back to keepalive tuning, not
            # force_close).
            connector = aiohttp.TCPConnector(
                limit=100,  # Max concurrent connections
                limit_per_host=20,  # Max per host
                ttl_dns_cache=300,  # DNS cache TTL
                keepalive_timeout=30  # Reuse idle sockets across poll cycles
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
                
                # Timeout is already set on the session (see _ensure_session); no
                # per-request ClientTimeout object needed — avoids per-call churn.
                async with self.session.post(
                    self.BASE_URL,
                    json=payload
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
        # Single fetch; parsing is delegated to the pure parse_positions() helper
        # so the same logic is reused by the batch poll without a second call.
        user_state = await self.get_user_state(address)
        return parse_positions(user_state)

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

    async def get_wallet_states_batch(self, addresses: List[str]) -> Dict[str, Optional[dict]]:
        """Fetch the raw clearinghouseState for many wallets in ONE parallel pass.

        Objective: replace the old two-batch poll (get_wallet_positions_batch +
        get_user_states_batch), which fetched clearinghouseState twice per wallet,
        with a single gathered fetch. Callers derive positions via parse_positions()
        and account value via account_value_from_state() from each returned state —
        no second network round-trip.
        Rationale: positions and accountValue live in the same response; the second
        batch was 100% redundant (~151 wasted calls/cycle).
        Dependencies: get_user_state, asyncio.gather.
        Expected output: dict addr -> raw state dict, or None when the fetch raised
        or _post returned None (preserves the P0 #3 None-vs-[] contract once
        parse_positions is applied).
        How to test: patch get_user_state to return a known dict / raise; assert the
        map contains the dict / None respectively.
        """
        tasks = [self.get_user_state(addr) for addr in addresses]
        results = await asyncio.gather(*tasks, return_exceptions=True)

        states: Dict[str, Optional[dict]] = {}
        for addr, result in zip(addresses, results):
            states[addr] = None if isinstance(result, Exception) else result
        return states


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
