#!/usr/bin/env python3
"""
LIQ_test_sync_safety.py — regression tests for the 429 phantom-close fix.

Proves the core safety property: a FAILED exchange read (e.g. HTTP 429) is
never mistaken for "position closed", so no phantom close is booked; only a
SUCCESSFUL snapshot that shows the coin absent closes a position.

Run: python LIQ_test_sync_safety.py   (exit 0 = all pass)
No network — the exchange client is faked.
"""

import threading
import types

from hyperliquid_live import HyperliquidLive
from live_trading_engine import LiveTradingEngine


# ── fakes ──────────────────────────────────────────────────────────────────
class FakeInfo:
    """Stand-in for hyperliquid SDK Info; user_state either raises or returns."""
    def __init__(self, state=None, raise_exc=None):
        self._state, self._raise = state, raise_exc

    def user_state(self, _addr):
        if self._raise:
            raise self._raise
        return self._state


def _hl(state=None, raise_exc=None):
    """A HyperliquidLive with no network — only .info + .vault_address set."""
    hl = object.__new__(HyperliquidLive)
    hl.info = FakeInfo(state, raise_exc)
    hl.vault_address = "0xtest"
    return hl


def _state_with_btc(size=0.01):
    return {
        "assetPositions": [
            {"position": {"coin": "BTC", "szi": str(size), "entryPx": "63000",
                          "unrealizedPnl": "1.5", "leverage": {"value": 5},
                          "liquidationPx": "0", "marginUsed": "15",
                          "positionValue": "630"}}
        ],
        "marginSummary": {"accountValue": "1000", "totalMarginUsed": "15",
                          "totalNtlPos": "630", "totalRawUsd": "1000",
                          "withdrawable": "985"},
    }


def _empty_state():
    return {"assetPositions": [],
            "marginSummary": {"accountValue": "1000", "totalMarginUsed": "0",
                              "totalNtlPos": "0", "totalRawUsd": "1000",
                              "withdrawable": "1000"}}


def _engine(hl):
    """A LiveTradingEngine shell (no __init__/network) with the bits sync needs."""
    e = object.__new__(LiveTradingEngine)
    e.hl = hl
    e.open_positions = {"P1": {"coin": "BTC", "entry_price": 63000.0,
                               "unrealized_pnl": 0.0}}
    e.positions_lock = threading.Lock()
    e.portfolio = {"balance": 1000.0, "unrealized_pnl": 0.0, "margin_used": 0.0}
    e.event_logger = types.SimpleNamespace(log_external_closure=lambda *a, **k: None)
    e.closed = []                      # record close_position calls
    e.close_position = lambda pid, px, reason: e.closed.append((pid, px, reason))
    return e


# ── tests ──────────────────────────────────────────────────────────────────
def test_parse_position():
    st = _state_with_btc()
    assert HyperliquidLive.parse_position(st, "BTC")["size"] == 0.01
    assert HyperliquidLive.parse_position(st, "ETH") is None          # absent
    assert HyperliquidLive.parse_position(_empty_state(), "BTC") is None
    print("✅ parse_position: present/absent/empty")


def test_get_position_raises_on_error():
    hl = _hl(raise_exc=RuntimeError("(429) rate limited"))
    raised = False
    try:
        hl.get_position("BTC")
    except RuntimeError:
        raised = True
    assert raised, "get_position must RAISE on API error, not return None"
    # And returns None (not raise) when the snapshot genuinely has no position:
    assert _hl(state=_empty_state()).get_position("BTC") is None
    print("✅ get_position: raises on 429, None only when truly flat")


def test_sync_skips_on_429_no_phantom_close():
    e = _engine(_hl(raise_exc=RuntimeError("(429) rate limited")))
    e.sync_positions_with_exchange()
    assert e.closed == [], f"PHANTOM CLOSE booked on 429! {e.closed}"
    assert "P1" in e.open_positions, "position must stay tracked after 429"
    print("✅ sync on 429: no close booked, position kept tracked")


def test_sync_closes_when_truly_absent():
    e = _engine(_hl(state=_empty_state()))     # successful snapshot, BTC gone
    e.sync_positions_with_exchange()
    assert len(e.closed) == 1 and e.closed[0][0] == "P1", e.closed
    print("✅ sync on confirmed-absent: closes exactly once")


def test_sync_updates_pnl_when_present():
    e = _engine(_hl(state=_state_with_btc()))
    e.sync_positions_with_exchange()
    assert e.closed == [], "must not close a present position"
    assert e.open_positions["P1"]["unrealized_pnl"] == 1.5
    assert e.portfolio["balance"] == 1000.0     # account value from same snapshot
    print("✅ sync on present: pnl updated, balance from shared snapshot")


def test_apply_account_value_guards_zero():
    e = _engine(_hl())
    e.portfolio["balance"] = 999.0
    e._apply_account_value({"account_value": 0.0})   # error sentinel
    assert e.portfolio["balance"] == 999.0, "zero sentinel must not clobber balance"
    e._apply_account_value({"account_value": 1234.0, "total_margin_used": 5.0})
    assert e.portfolio["balance"] == 1234.0
    print("✅ _apply_account_value: ignores zero sentinel, applies real value")


if __name__ == "__main__":
    test_parse_position()
    test_get_position_raises_on_error()
    test_sync_skips_on_429_no_phantom_close()
    test_sync_closes_when_truly_absent()
    test_sync_updates_pnl_when_present()
    test_apply_account_value_guards_zero()
    print("\n🎉 ALL PASS — failed reads never book a phantom close")
