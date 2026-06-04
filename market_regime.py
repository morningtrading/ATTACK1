#!/usr/bin/env python3
"""
Market Regime Detector
Fetches BTC data from Hyperliquid and determines trend direction.
Used for signal filtering (when enabled) and dashboard display.
"""

import requests
import time
from datetime import datetime

HYPERLIQUID_API = "https://api.hyperliquid.xyz/info"


def fetch_btc_candles(interval="1h", days=7):
    """Fetch BTC OHLCV candles from Hyperliquid."""
    try:
        # Hyperliquid candle snapshot
        end_time = int(time.time() * 1000)
        start_time = end_time - (days * 24 * 60 * 60 * 1000)

        payload = {
            "type": "candleSnapshot",
            "req": {
                "coin": "BTC",
                "interval": interval,
                "startTime": start_time,
                "endTime": end_time
            }
        }
        resp = requests.post(HYPERLIQUID_API, json=payload, timeout=10)
        data = resp.json()

        if not data:
            return []

        candles = []
        for c in data:
            candles.append({
                "time": datetime.fromtimestamp(c["t"] / 1000),
                "open": float(c["o"]),
                "high": float(c["h"]),
                "low": float(c["l"]),
                "close": float(c["c"]),
                "volume": float(c["v"]),
            })
        return candles
    except Exception as e:
        print(f"Error fetching BTC candles: {e}")
        return []


def fetch_btc_price():
    """Fetch current BTC mid price."""
    try:
        payload = {"type": "allMids"}
        resp = requests.post(HYPERLIQUID_API, json=payload, timeout=5)
        data = resp.json()
        for key in ["BTC", "@1"]:
            if key in data:
                return float(data[key])
        return 0
    except Exception:
        return 0


def calc_ema(values, period):
    """Calculate EMA from a list of values."""
    if len(values) < period:
        return None
    multiplier = 2 / (period + 1)
    ema = sum(values[:period]) / period
    for val in values[period:]:
        ema = (val - ema) * multiplier + ema
    return ema


def calc_sma(values, period):
    """Calculate SMA from a list of values."""
    if len(values) < period:
        return None
    return sum(values[-period:]) / period


def detect_regime(candles=None):
    """
    Detect market regime from BTC candles.

    Returns dict with:
      - regime: 'bullish' | 'bearish' | 'neutral'
      - price: current BTC price
      - ema_20: 20-period EMA (1h)
      - ema_50: 50-period EMA (1h)
      - sma_200: 200-period SMA (1h) if available
      - trend_strength: -1.0 to 1.0
      - details: human-readable explanation
      - timestamp: when computed
    """
    if candles is None:
        candles = fetch_btc_candles("1h", 7)

    if not candles:
        return {
            "regime": "unknown",
            "price": fetch_btc_price(),
            "ema_20": None,
            "ema_50": None,
            "sma_200": None,
            "trend_strength": 0,
            "details": "No candle data available",
            "timestamp": datetime.now().isoformat()
        }

    closes = [c["close"] for c in candles]
    price = closes[-1]

    ema_20 = calc_ema(closes, 20)
    ema_50 = calc_ema(closes, 50)
    sma_200 = calc_sma(closes, 200)

    # Trend strength: how far price is from EMA20 as percentage
    if ema_20 and ema_20 > 0:
        trend_strength = (price - ema_20) / ema_20
    else:
        trend_strength = 0

    # Regime logic
    signals = []

    if ema_20:
        if price > ema_20:
            signals.append(1)  # bullish
        else:
            signals.append(-1)  # bearish

    if ema_50:
        if price > ema_50:
            signals.append(1)
        else:
            signals.append(-1)

    if ema_20 and ema_50:
        if ema_20 > ema_50:
            signals.append(1)  # golden cross territory
        else:
            signals.append(-1)  # death cross territory

    # Price momentum: compare to 24h ago
    if len(closes) >= 24:
        price_24h = closes[-24]
        if price > price_24h:
            signals.append(1)
        else:
            signals.append(-1)

    avg_signal = sum(signals) / len(signals) if signals else 0

    if avg_signal >= 0.5:
        regime = "bullish"
    elif avg_signal <= -0.5:
        regime = "bearish"
    else:
        regime = "neutral"

    # Build details
    parts = []
    if ema_20:
        parts.append(f"EMA20: ${ema_20:,.0f} ({'above' if price > ema_20 else 'below'})")
    if ema_50:
        parts.append(f"EMA50: ${ema_50:,.0f} ({'above' if price > ema_50 else 'below'})")
    if ema_20 and ema_50:
        parts.append(f"EMA20{'>' if ema_20 > ema_50 else '<'}EMA50")
    if len(closes) >= 24:
        change_24h = (price - closes[-24]) / closes[-24] * 100
        parts.append(f"24h: {change_24h:+.1f}%")

    details = " | ".join(parts) if parts else "Insufficient data"

    return {
        "regime": regime,
        "price": price,
        "ema_20": ema_20,
        "ema_50": ema_50,
        "sma_200": sma_200,
        "trend_strength": round(trend_strength, 4),
        "details": details,
        "signals_count": len(signals),
        "bullish_signals": sum(1 for s in signals if s > 0),
        "bearish_signals": sum(1 for s in signals if s < 0),
        "timestamp": datetime.now().isoformat()
    }


def should_allow_signal(regime_data, direction, reverse=False):
    """
    Check if a signal direction aligns with market regime.
    reverse=True: only allow counter-trend trades (our wallets trade against BTC)
    Returns (allow: bool, reason: str)
    """
    regime = regime_data.get("regime", "unknown")

    if regime == "unknown":
        return True, "regime unknown, allowing all"

    if reverse:
        # Counter-trend: when bullish, only SHORT; when bearish, only LONG
        if regime == "bullish" and direction == "LONG":
            return False, f"BTC bullish, blocking LONG (reverse filter: want SHORT)"
        if regime == "bearish" and direction == "SHORT":
            return False, f"BTC bearish, blocking SHORT (reverse filter: want LONG)"
        return True, f"BTC {regime}, {direction} counter-trend ✓"
    else:
        # Normal: when bullish, only LONG; when bearish, only SHORT
        if regime == "bullish" and direction == "SHORT":
            return False, f"BTC bullish, blocking SHORT"
        if regime == "bearish" and direction == "LONG":
            return False, f"BTC bearish, blocking LONG"
        return True, f"BTC {regime}, {direction} aligned"


if __name__ == "__main__":
    print("Fetching BTC regime...")
    result = detect_regime()
    print(f"Regime: {result['regime']}")
    print(f"Price: ${result['price']:,.2f}")
    print(f"EMA20: ${result['ema_20']:,.2f}" if result['ema_20'] else "EMA20: n/a")
    print(f"EMA50: ${result['ema_50']:,.2f}" if result['ema_50'] else "EMA50: n/a")
    print(f"Trend strength: {result['trend_strength']}")
    print(f"Details: {result['details']}")
    print(f"Signals: {result['bullish_signals']} bullish / {result['bearish_signals']} bearish")
