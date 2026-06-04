#!/usr/bin/env python3
"""
LIQ_telegram_notifier.py — Telegram trade notifications for LIQUID_ATTACK.

Objective
    Send a Telegram message on every trade open / close so the operator can
    follow the live copy-trading bot from their phone.

Rationale
    The bot runs headless. A push channel that mirrors each fill (and its PnL
    on close) is the cheapest "is it alive / what did it just do" signal, and
    Telegram's Bot API needs nothing but an HTTPS POST.

Design (adapted from HLBOOST src/notifications/telegram.py)
    - Best-effort / fire-and-forget: NEVER raises into caller code. A network
      blip or bad token must not interrupt trading — it logs a warning and
      returns False.
    - Config is *passed in* (the engine's config module), not imported here, so
      the same module serves both the live and paper engines. Paper config has
      no TELEGRAM_* keys → getattr() defaults disable it silently.

Dependencies
    requests (already a pinned project dependency); reads credentials that
    config_live loads from .env.

Credentials (never committed — live in .env, read by config_live):
    TELEGRAM_BOT_TOKEN, TELEGRAM_CHAT_ID

Toggles (config_live.py):
    TELEGRAM_ENABLED, TELEGRAM_NOTIFY_OPEN, TELEGRAM_NOTIFY_CLOSE,
    TELEGRAM_TIMEOUT_SEC

How to test
    python LIQ_telegram_notifier.py        # sends a test message, prints result
"""

import logging

import requests

LOG = logging.getLogger("liquid_attack.telegram")

API_BASE = "https://api.telegram.org"


# ──────────────────────────────────────────────────────────────────────────
# Credentials / enablement
# ──────────────────────────────────────────────────────────────────────────
def _creds(cfg):
    """Return (token, chat_id) if Telegram is enabled and both creds present.

    Returns None otherwise so callers can no-op cheaply. `cfg` is the config
    module (e.g. config_live); missing attributes default to disabled.
    """
    if not getattr(cfg, "TELEGRAM_ENABLED", False):
        return None
    token = (getattr(cfg, "TELEGRAM_BOT_TOKEN", "") or "").strip()
    chat_id = str(getattr(cfg, "TELEGRAM_CHAT_ID", "") or "").strip()
    if not token or not chat_id:
        return None
    return token, chat_id


# ──────────────────────────────────────────────────────────────────────────
# Low-level send
# ──────────────────────────────────────────────────────────────────────────
def send(cfg, text, parse_mode="HTML", timeout=None):
    """POST `text` to the configured chat via Telegram's sendMessage.

    Returns True on confirmed delivery, False otherwise. Never raises.
    parse_mode="HTML" enables <b>bold</b> / <code> in the message body.
    """
    creds = _creds(cfg)
    if creds is None:
        return False
    token, chat_id = creds
    if timeout is None:
        timeout = getattr(cfg, "TELEGRAM_TIMEOUT_SEC", 10)

    url = f"{API_BASE}/bot{token}/sendMessage"
    payload = {
        "chat_id": chat_id,
        "text": text,
        "parse_mode": parse_mode,
        "disable_web_page_preview": "true",
    }
    try:
        resp = requests.post(url, data=payload, timeout=timeout)
    except requests.RequestException as exc:
        LOG.warning("Telegram sendMessage failed: %s", exc)
        return False

    if resp.status_code != 200:
        LOG.warning("Telegram sendMessage HTTP %d: %s", resp.status_code, resp.text[:200])
        return False
    body = resp.json()
    if not body.get("ok"):
        LOG.warning("Telegram sendMessage rejected: %s", body.get("description"))
        return False
    return True


# ──────────────────────────────────────────────────────────────────────────
# Formatting helpers
# ──────────────────────────────────────────────────────────────────────────
def _short(addr):
    """Abbreviate a wallet address: 0x1234…cdef."""
    if not addr:
        return "?"
    return f"{addr[:6]}…{addr[-4:]}" if len(addr) > 12 else addr


def _money(x, sign=False):
    if x is None:
        return "—"
    if sign:
        return f"{'+' if x >= 0 else '-'}${abs(x):,.2f}"
    return f"${x:,.2f}"


def _duration(seconds):
    """Human duration from seconds: '1h 04m', '12m 30s', '45s'."""
    if seconds is None:
        return "—"
    seconds = int(seconds)
    h, rem = divmod(seconds, 3600)
    m, s = divmod(rem, 60)
    if h:
        return f"{h}h {m:02d}m"
    if m:
        return f"{m}m {s:02d}s"
    return f"{s}s"


# ──────────────────────────────────────────────────────────────────────────
# Event senders — one message per trade
# ──────────────────────────────────────────────────────────────────────────
def notify_trade_opened(cfg, position):
    """Send an open message built from a position_data dict.

    Best-effort: returns False (no send) when disabled or open-notify is off.
    """
    if not getattr(cfg, "TELEGRAM_NOTIFY_OPEN", True):
        return False
    direction = position.get("direction", "?")
    emoji = "🟢" if direction == "LONG" else "🔴"
    leverage = position.get("leverage", 0)
    margin = position.get("margin_used", 0.0)
    size = position.get("size", 0.0)
    entry = position.get("entry_price", 0.0)
    notional = size * entry if (size and entry) else 0.0

    text = (
        f"{emoji} <b>OPEN {direction} {position.get('coin', '?')}</b>\n"
        f"size: <b>{size:.4f}</b>  ({_money(notional)} notional)\n"
        f"entry: <b>{_money(entry)}</b>   lev: <b>{leverage}x</b>   "
        f"margin: <b>{_money(margin)}</b>\n"
        f"TP: {_money(position.get('tp_price'))}   "
        f"SL: {_money(position.get('sl_price'))}\n"
        f"copy: <code>{_short(position.get('wallet_address'))}</code>   "
        f"id: <code>{position.get('position_id', '?')}</code>"
    )
    return send(cfg, text)


def notify_trade_closed(cfg, trade):
    """Send a close message built from a trade dict (incl. realized PnL)."""
    if not getattr(cfg, "TELEGRAM_NOTIFY_CLOSE", True):
        return False
    pnl = trade.get("pnl", 0.0)
    margin = trade.get("margin_used", 0.0)
    pnl_pct = (pnl / margin * 100.0) if margin else 0.0
    emoji = "💰" if pnl > 0 else ("💸" if pnl < 0 else "⬜")
    direction = trade.get("direction", "?")

    text = (
        f"{emoji} <b>CLOSE {direction} {trade.get('coin', '?')}</b>  "
        f"<b>{_money(pnl, sign=True)}</b> ({pnl_pct:+.1f}%)\n"
        f"reason: <code>{trade.get('exit_reason', '—')}</code>\n"
        f"{_money(trade.get('entry_price'))} → {_money(trade.get('exit_price'))}   "
        f"lev: <b>{trade.get('leverage', 0)}x</b>\n"
        f"held: {_duration(trade.get('duration_seconds'))}   "
        f"copy: <code>{_short(trade.get('wallet_address'))}</code>\n"
        f"id: <code>{trade.get('trade_id', '?')}</code>"
    )
    return send(cfg, text)


# ──────────────────────────────────────────────────────────────────────────
# Connection test
# ──────────────────────────────────────────────────────────────────────────
def test_connection(cfg):
    """Send a one-off test message and report the outcome to stdout.

    Returns True iff Telegram confirmed delivery.
    """
    creds = _creds(cfg)
    if creds is None:
        print("❌ Telegram not configured: set TELEGRAM_ENABLED=True and "
              "TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID in .env")
        return False
    ok = send(cfg, "✅ <b>LIQUID_ATTACK</b> — Telegram connection test OK")
    print("✅ Telegram test message delivered" if ok
          else "❌ Telegram test FAILED — check token/chat_id and network")
    return ok


if __name__ == "__main__":
    import config_live as _cfg
    test_connection(_cfg)
