#!/usr/bin/env python3
"""
Display Utilities for Apexliquid Copy Trading Bot
Centralized display functions with ASCII art headers and formatted tables
"""

import time
import pandas as pd
from datetime import datetime, timedelta
from pathlib import Path
from typing import Optional, Dict, List

# ============================================================================
# ANSI COLOR CODES
# ============================================================================

class Colors:
    """ANSI color codes for terminal output"""
    RESET = '\033[0m'
    BOLD = '\033[1m'
    
    # Regular colors
    RED = '\033[91m'
    GREEN = '\033[92m'
    YELLOW = '\033[93m'
    BLUE = '\033[94m'
    MAGENTA = '\033[95m'
    CYAN = '\033[96m'
    WHITE = '\033[97m'
    GREY = '\033[90m'
    BLACK = '\033[30m'
    DARK_BLUE = '\033[34m'
    
    # Background colors
    BG_RED = '\033[101m'
    BG_GREEN = '\033[102m'
    BG_YELLOW = '\033[103m'
    BG_BLUE = '\033[104m'
    BG_MAGENTA = '\033[105m'
    BG_CYAN = '\033[106m'

# ============================================================================
# ASCII ART CONSTANTS
# ============================================================================

ASCII_SIGNALS = """
 ███████ ██  ██████  ███    ██  █████  ██      ███████ 
 ██      ██ ██       ████   ██ ██   ██ ██      ██      
 ███████ ██ ██   ███ ██ ██  ██ ███████ ██      ███████ 
      ██ ██ ██    ██ ██  ██ ██ ██   ██ ██           ██ 
 ███████ ██  ██████  ██   ████ ██   ██ ███████ ███████ 
"""

ASCII_PORTFOLIO = """
 ██████   ██████  ██████  ████████ ███████  ██████  ██      ██  ██████  
 ██   ██ ██    ██ ██   ██    ██    ██      ██    ██ ██      ██ ██    ██ 
 ██████  ██    ██ ██████     ██    █████   ██    ██ ██      ██ ██    ██ 
 ██      ██    ██ ██   ██    ██    ██      ██    ██ ██      ██ ██    ██ 
 ██       ██████  ██   ██    ██    ██       ██████  ███████ ██  ██████  
"""

ASCII_STATUS = """
 ███████ ████████  █████  ████████ ██    ██ ███████ 
 ██         ██    ██   ██    ██    ██    ██ ██      
 ███████    ██    ███████    ██    ██    ██ ███████ 
      ██    ██    ██   ██    ██    ██    ██      ██ 
 ███████    ██    ██   ██    ██     ██████  ███████ 
"""

ASCII_LIVE_MODE = """
 ██      ██ ██    ██ ███████     ███    ███  ██████  ██████  ███████ 
 ██      ██ ██    ██ ██          ████  ████ ██    ██ ██   ██ ██      
 ██      ██ ██    ██ █████       ██ ████ ██ ██    ██ ██   ██ █████   
 ██      ██  ██  ██  ██          ██  ██  ██ ██    ██ ██   ██ ██      
 ███████ ██   ████   ███████     ██      ██  ██████  ██████  ███████ 
"""

ASCII_WALLET_STATUS = """
 ██     ██  █████  ██      ██      ███████ ████████     ███████ ████████  █████  ████████ ██    ██ ███████ 
 ██     ██ ██   ██ ██      ██      ██         ██        ██         ██    ██   ██    ██    ██    ██ ██      
 ██  █  ██ ███████ ██      ██      █████      ██        ███████    ██    ███████    ██    ██    ██ ███████ 
 ██ ███ ██ ██   ██ ██      ██      ██         ██             ██    ██    ██   ██    ██    ██    ██      ██ 
  ███ ███  ██   ██ ███████ ███████ ███████    ██        ███████    ██    ██   ██    ██     ██████  ███████ 
"""

# ============================================================================
# UTILITY FUNCTIONS
# ============================================================================

def format_positions_summary(open_positions: dict) -> str:
    """
    Format open positions with direction emojis
    
    Args:
        open_positions: Dictionary of positions {pos_id: {coin, direction, ...}}
        
    Returns:
        Comma-separated string like "📈BTC, 📉ETH, 📈HYPE"
    """
    if not open_positions:
        return "None"
    
    coins_list = []
    for pos_id, pos in open_positions.items():
        direction_emoji = "📈" if pos['direction'] == "LONG" else "📉"
        pid = pos.get('position_id', '')
        pid_str = f"[{pid}]" if pid else ""
        coins_list.append(f"{direction_emoji}{pos['coin']}{pid_str}")
    
    return ", ".join(coins_list)


def get_bot_statistics(trades_file: Path, start_time: datetime) -> Optional[Dict]:
    """
    Calculate bot statistics from trade history CSV
    
    Args:
        trades_file: Path to live_trades.csv
        start_time: DateTime when bot started
        
    Returns:
        Dictionary with statistics or None if no trades
    """
    try:
        if not trades_file.exists():
            return None
        
        df = pd.read_csv(trades_file)
        if len(df) == 0:
            return None
        
        # Calculate statistics
        total_trades = len(df)
        total_pnl = df['pnl'].sum()
        wins = (df['pnl'] > 0).sum()
        losses = (df['pnl'] < 0).sum()
        win_rate = (wins / total_trades * 100) if total_trades > 0 else 0
        
        # Count long/short trades
        long_trades = (df['direction'] == 'LONG').sum()
        short_trades = (df['direction'] == 'SHORT').sum()
        
        # Calculate average hold time
        avg_duration_sec = df['duration_seconds'].mean()
        avg_duration_min = avg_duration_sec / 60 if pd.notna(avg_duration_sec) else 0
        
        # Time since bot started
        uptime = datetime.now() - start_time
        hours = uptime.total_seconds() / 3600
        
        return {
            'total_trades': total_trades,
            'total_pnl': total_pnl,
            'wins': wins,
            'losses': losses,
            'win_rate': win_rate,
            'long_trades': long_trades,
            'short_trades': short_trades,
            'avg_duration_min': avg_duration_min,
            'uptime_hours': hours
        }
    except Exception as e:
        print(f"⚠️ Error calculating statistics: {e}")
        return None


# ============================================================================
# DISPLAY FUNCTIONS
# ============================================================================

def classify_signal_filter(signal: Dict) -> Dict:
    """Single source of truth for the display-side BUY-signal pass/fail check.

    Objective: dedupe the identical filter logic that was copy-pasted into both
    print_signals_table and print_signals_table_compact (drift risk — a filter
    rule change had to be edited in two places).
    Rationale: this is a DISPLAY approximation (value threshold + blocklists only);
    the authoritative gate lives in the trading engine. Keeping one helper means
    the two tables can never disagree.
    Returns: dict(position_value, blocked_wallet, blocked_coin, value_check,
    will_pass, min_val). config_live preferred, paper config as fallback.
    How to test: a sub-threshold value -> value_check False, will_pass False; a
    blocked wallet/coin -> will_pass False regardless of value.
    """
    try:
        import config_live as cf
    except Exception:
        import config_paper_v3 as cf
    position_value = float(signal.get('position_value', 0) or 0.0)
    wallet_address = (signal.get('wallet_address', '') or '')
    coin = signal.get('coin', '')
    blocked_traders = getattr(cf, 'BLOCKED_TRADERS', [])
    blocked_coins = getattr(cf, 'BLOCKED_COINS', [])
    min_val = getattr(cf, 'MIN_SIGNAL_VALUE_USD', 0)
    blocked_wallet = wallet_address.lower() in [w.lower() for w in blocked_traders]
    blocked_coin = coin in blocked_coins
    value_check = position_value >= min_val
    will_pass = value_check and not (blocked_wallet or blocked_coin)
    return {
        'position_value': position_value,
        'blocked_wallet': blocked_wallet,
        'blocked_coin': blocked_coin,
        'value_check': value_check,
        'will_pass': will_pass,
        'min_val': min_val,
    }


def print_signals_table(signals: List[Dict]):
    """
    Display detected signals in a formatted table with ASCII art header
    
    Args:
        signals: List of signal dictionaries with keys:
                 signal_type, wallet_address, coin, direction, size, 
                 leverage, entry_price, position_value, trader_account_value,
                 unleveraged_position_value, skin_in_game_pct
    """
    if not signals:
        return
    
    print("\n" + "_" * 174)
    print(f"{Colors.CYAN}{ASCII_SIGNALS.center(174)}{Colors.RESET}")
    print("_" * 174)
    print(f"{'#':<4} {'ID':<8} {'Type':<6} {'Wallet':<20} {'Coin':<8} {'Dir':<6} {'Size':<16} {'Lev':<5} {'Entry Price':<15} {'Position (Unlev)':<18} {'Skin %':<10} {'Margin %':<10} {'Take':<4}")
    print("-" * 174)
    
    for i, signal in enumerate(signals, 1):
        signal_type = signal['signal_type']
        emoji = "🟢" if signal_type == "BUY" else "🔴"
        wallet_addr = signal.get('wallet_address', '')
        wallet_short = f"{wallet_addr[:6]}...{wallet_addr[-4:]}"
        # Make wallet a clickable link (OSC 8)
        url = f"https://apexliquid.bot/detail?address={wallet_addr}"
        wallet_link = f"\033]8;;{url}\033\\{wallet_short}\033]8;;\033\\"
        
        # Unleveraged position value (true capital exposure)
        unleveraged_value = signal.get('unleveraged_position_value', 0)
        unleveraged_str = f"${unleveraged_value:,.0f}" if unleveraged_value > 0 else "N/A"
        
        # Skin-in-game % (PRIMARY measure of conviction)
        skin_pct = signal.get('skin_in_game_pct', 0)
        skin_str = f"{skin_pct:.1f}%" if skin_pct > 0 else "N/A"
        
        # Add conviction indicator
        if skin_pct >= 10:
            skin_str += " 🔥"  # High conviction
        elif skin_pct >= 5:
            skin_str += " ✓"   # Good
        elif skin_pct > 0:
            skin_str += " ⚠️"  # Low
        
        # Calculate margin % if trader account value is available
        margin_pct_str = "N/A"
        trader_account_value = signal.get('trader_account_value', 0)
        if trader_account_value > 0 and signal.get('leverage', 0) > 0:
            position_margin = signal['position_value'] / signal['leverage']
            margin_pct = (position_margin / trader_account_value) * 100
            margin_pct_str = f"{margin_pct:.1f}%"
        
        # Size with unit (coin)
        coin = signal.get('coin', '')
        size_val = signal.get('size', 0)
        size_str = f"{size_val:.4f} {coin}".strip()
        
        # Check if signal will pass basic filters via the shared classifier
        # (full filtering logic is in live_trading_engine; this is a display proxy).
        _f = classify_signal_filter(signal)
        position_value = _f['position_value']
        coin = signal.get('coin', '')
        trader_account_value = signal.get('trader_account_value', 0)
        skin_in_game_pct = signal.get('skin_in_game_pct', 0)
        blocked_wallet = _f['blocked_wallet']
        blocked_coin = _f['blocked_coin']
        MIN_SIGNAL_VALUE_USD = _f['min_val']

        # For SELL signals (closes), don't show PASS/FAIL - we always follow closes
        if signal_type == 'SELL':
            take_icon = "🔄 CLOSE"
        else:
            # For BUY signals (opens), check if they pass filters (value-only)
            value_check = _f['value_check']
            will_pass = _f['will_pass']
            # Debug: log every BUY signal evaluation to disk — but ONLY when
            # DEBUG_SIGNAL_FILTER is enabled. This used to fire on every rendered
            # signal every tick (per-tick disk I/O). Lazy config import avoids the
            # config_live <-> display_utils circular dependency.
            try:
                import config_live
                _debug_signal_filter = getattr(config_live, 'DEBUG_SIGNAL_FILTER', False)
            except Exception:
                _debug_signal_filter = False
            if _debug_signal_filter:
                debug_file = Path(__file__).parent / 'data' / 'signal_filter_debug.log'
                debug_file.parent.mkdir(exist_ok=True)
                unleveraged_value = signal.get('unleveraged_position_value', 0)
                with open(debug_file, 'a') as f:
                    f.write(f"{datetime.now().isoformat()} | Signal {i} {coin} {signal_type} | "
                           f"PosVal=${position_value:.0f} UnlevVal=${unleveraged_value:.0f} Skin={skin_in_game_pct:.1f}% | "
                           f"value_check={value_check} | blocked_wallet={blocked_wallet} blocked_coin={blocked_coin} | "
                           f"will_pass={will_pass}\n")
            
            # Print debug for signals that should fail but might incorrectly pass
            # Value-only debug (simplified)
            if position_value < MIN_SIGNAL_VALUE_USD:
                if will_pass:
                    print(f"\n🐛 BUG: Signal {i} {coin} ${position_value:.0f} shows PASS but should FAIL!")
                    print(f"    value_check={value_check}, will_pass={will_pass}")
                    print(f"    trader_account_value={trader_account_value}, blocked={blocked_wallet or blocked_coin}\n")
                else:
                    print(f"\n🔍 Signal {i} {coin} ${position_value:.0f} → FAIL (correct)")
            
            take_icon = "✅ PASS" if will_pass else ""
        
        sig_id = signal.get('SignID', '')
        print(f"{i:<4} {sig_id:<8} {emoji} {signal_type:<4} {wallet_link:<20} {coin:<8} {signal['direction']:<6} "
              f"{size_str:<16} {int(signal['leverage']):<4}x ${signal['entry_price']:<14,.2f} {unleveraged_str:<18} {skin_str:<10} {margin_pct_str:<10} {take_icon:<8}")
    
    print("_" * 174)


def print_signals_table_compact(signals: List[Dict]):
    """Render a compact signals table (narrow width, fewer chars per column).
    Does not print ASCII art headers or debug lines."""
    if not signals:
        return

    # Header
    headers = (
        f"{'#':<3} {'ID':<8} {'Sig':<2} {'Ago(m)':>6} {'Wallet':<14} {'Coin':<5} {'D':<1} "
        f"{'Size':>10} {'Lev':>4} {'Entry':>10} {'Unlev$':>10} {'Skin%':>6} {'Mrgn%':>6} {'Class':<18}"
    )
    sep = "-" * len(headers)
    print("\n" + headers)
    print(sep)

    # Rows
    for i, s in enumerate(signals, 1):
        t = s.get('signal_type', '')
        sig_icon = '🟢' if t == 'BUY' else '🔴'
        wallet = s.get('wallet_address', '')
        short = f"{wallet[:6]}...{wallet[-4:]}" if len(wallet) >= 10 else wallet
        url = f"https://apexliquid.bot/detail?address={wallet}"
        wallet_link = f"\033]8;;{url}\033\\{short}\033]8;;\033\\"

        # Age in minutes
        age_str = "-"
        ts = s.get('timestamp')
        if ts:
            try:
                ts_parsed = datetime.fromisoformat(ts.replace('Z', '+00:00'))
                now_dt = datetime.now(ts_parsed.tzinfo) if ts_parsed.tzinfo else datetime.now()
                mins = int(max(0, (now_dt - ts_parsed).total_seconds() // 60))
                age_str = str(mins)
            except Exception:
                age_str = "-"

        coin = s.get('coin', '')
        d = s.get('direction', '')
        dshort = 'L' if d == 'LONG' else ('S' if d == 'SHORT' else '?')
        size = s.get('size', 0.0)
        lev = int(s.get('leverage', 0) or 0)
        entry = float(s.get('entry_price', 0) or 0.0)
        unlev = float(s.get('unleveraged_position_value', 0) or 0.0)
        skin = float(s.get('skin_in_game_pct', 0) or 0.0)
        # margin %
        marg = ''
        tav = float(s.get('trader_account_value', 0) or 0.0)
        if tav > 0 and lev > 0:
            position_margin = (s.get('position_value', 0.0) or 0.0) / lev
            marg = f"{(position_margin / tav) * 100:,.1f}"
        else:
            marg = ''
        # Determine classification
        klass = ''
        if t == 'SELL':
            klass = 'CLOSE'
        else:
            _f = classify_signal_filter(s)
            pv = _f['position_value']
            min_val = _f['min_val']
            bw = _f['blocked_wallet']
            bc = _f['blocked_coin']
            will_pass = _f['will_pass']
            if will_pass:
                klass = 'PASS'
            else:
                reasons = []
                if pv < min_val:
                    reasons.append('Value')
                if bw:
                    reasons.append('Wallet')
                if bc:
                    reasons.append('Coin')
                klass = 'FILTER' if not reasons else ('FILTER:' + '+'.join(reasons))

        # Clamp class to a fixed width for alignment
        klass_disp = klass
        if len(klass_disp) > 18:
            klass_disp = klass_disp[:17] + '…'
        row_line = (
            f"{i:<3} {s.get('SignID',''):<8} {sig_icon:<2} {age_str:>6} {wallet_link:<14} {coin:<5} {dshort:<1} "
            f"{size:>10.4f} {lev:>4} {entry:>10,.2f} {unlev:>10,.0f} {skin:>6.1f} {marg:>6} {klass_disp:<18}"
        )
        # Color rules:
        # PASS -> green, FILTER* -> yellow, CLOSE -> black, else -> grey
        color_prefix = ""
        color_suffix = ""
        if klass.startswith('PASS'):
            color_prefix = Colors.GREEN
            color_suffix = Colors.RESET
        elif klass.startswith('FILTER'):
            color_prefix = Colors.YELLOW
            color_suffix = Colors.RESET
        elif klass.startswith('CLOSE'):
            color_prefix = Colors.DARK_BLUE
            color_suffix = Colors.RESET
        else:
            color_prefix = Colors.GREY
            color_suffix = Colors.RESET
        print(f"{color_prefix}{row_line}{color_suffix}")
    print(sep)


def print_status_table(trades_file: Path, start_time: datetime):
    """
    Display bot status table with statistics
    
    Args:
        trades_file: Path to live_trades.csv
        start_time: DateTime when bot started
    """
    stats = get_bot_statistics(trades_file, start_time)
    
    print("\n" + "_" * 100)
    print(f"{Colors.YELLOW}{ASCII_STATUS}{Colors.RESET}")
    print("_" * 100)
    
    if stats:
        # Format uptime
        uptime_str = f"{stats['uptime_hours']:.1f}h"
        if stats['uptime_hours'] >= 24:
            uptime_str = f"{stats['uptime_hours']/24:.1f}d"
        
        # PnL color indicator
        pnl_sign = "+" if stats['total_pnl'] >= 0 else ""
        pnl_emoji = "💰" if stats['total_pnl'] >= 0 else "📉"
        
        print(f"{'Metric':<30} {'Value':<30} {'Metric':<30} {'Value':<30}")
        print("-" * 100)
        print(f"{'⏱️  Uptime':<30} {uptime_str:<30} {'📈 Total Trades':<30} {stats['total_trades']:<30}")
        print(f"{pnl_emoji + ' Total PnL':<30} {pnl_sign}${stats['total_pnl']:.2f}{'':<30} {'✅ Wins':<30} {stats['wins']:<30}")
        print(f"{'🎯 Win Rate':<30} {stats['win_rate']:.1f}%{'':<30} {'❌ Losses':<30} {stats['losses']:<30}")
        print(f"{'📊 Long Trades':<30} {stats['long_trades']:<30} {'📊 Short Trades':<30} {stats['short_trades']:<30}")
        print(f"{'⏳ Avg Hold Time':<30} {stats['avg_duration_min']:.1f} min{'':<30} {'':<30} {'':<30}")
    else:
        print("ℹ️  No trades yet - statistics will appear after first completed trade".center(100))
    
    print("_" * 100)


def print_portfolio_table(account_info: dict, open_positions: dict, portfolio: dict, daily_pnl: float, safety_status: str = "🛡️ ACTIVE"):
    """
    Display portfolio table with account value, P&L, and positions
    
    Args:
        account_info: Dict with 'account_value' and 'total_margin_used'
        open_positions: Dict of open positions {pos_id: {coin, direction, ...}}
        portfolio: Dict with 'realized_pnl' and optional 'unrealized_pnl'
        daily_pnl: Daily profit/loss value
        safety_status: Safety monitor status string (default: "🛡️ ACTIVE")
    """
    balance = account_info['account_value']
    margin_used = account_info['total_margin_used']
    realized_pnl = portfolio['realized_pnl']
    unrealized_pnl = portfolio.get('unrealized_pnl', 0.0)
    total_equity = balance
    num_positions = len(open_positions)
    
    # Color indicators
    realized_color = "🟢" if realized_pnl >= 0 else "🔴"
    unrealized_color = "🟢" if unrealized_pnl >= 0 else "🔴"
    daily_color = "🟢" if daily_pnl >= 0 else "🔴"
    
    # Get positions summary
    positions_summary = format_positions_summary(open_positions)
    
    # Portfolio Table
    print("\n" + "_" * 100)
    print(f"{Colors.GREEN}{ASCII_PORTFOLIO}{Colors.RESET}")
    print("_" * 100)
    print(f"{'Account':<25} {'Value':<20} {'P&L':<25} {'Value':<20}")
    print("-" * 100)
    print(f"{'Balance':<25} ${balance:<19,.2f} {realized_color + ' Realized P&L':<25} ${realized_pnl:>19,.2f}")
    print(f"{'Equity':<25} ${total_equity:<19,.2f} {unrealized_color + ' Unrealized P&L':<25} ${unrealized_pnl:>19,.2f}")
    print(f"{'Margin Used':<25} ${margin_used:<19,.2f} {daily_color + ' Daily P&L':<25} ${daily_pnl:>19,.2f}")
    print(f"{'Open Positions':<25} {num_positions:<20} {'Safety Monitor':<25} {safety_status:<20}")
    
    if num_positions > 0:
        print("-" * 100)
        print(f"{'Positions:':<25} {positions_summary:<75}")
    
    print("_" * 100)


# Module-level TTL cache for get_hyperliquid_real_pnl().
# Objective: the default (no-arg) call runs every poll tick (~3s) via
# print_running_statistics; without a cache it globs ~/Downloads and reads an
# entire CSV every time. Cache the computed result and refresh at most once per
# REALPNL_CACHE_SECONDS. Dependencies: _compute_hyperliquid_real_pnl (core),
# config_live.REALPNL_CACHE_SECONDS (lazy-imported to avoid the circular import
# with config_live, which imports this module at line ~204).
_REALPNL_CACHE = {'value': None, 'ts': 0.0}


def _realpnl_cache_ttl() -> float:
    """Read the cache TTL from config, lazily, with a safe default (avoids the
    config_live <-> display_utils circular import at module load)."""
    try:
        import config_live
        return float(getattr(config_live, 'REALPNL_CACHE_SECONDS', 120))
    except Exception:
        return 120.0


def get_hyperliquid_real_pnl(hl_export_path: Path = None, bot_start_time: str = None):
    """Cached front door to _compute_hyperliquid_real_pnl.

    Only the hot path — both args None, i.e. the per-tick call — is cached, so
    callers that pass explicit args always get a fresh computation. Returns the
    same dict (or None) the core returns.
    How to test: call twice within the TTL with a stat-counter on disk reads;
    the second call should not re-read. Call with explicit args -> always fresh.
    """
    if hl_export_path is not None or bot_start_time is not None:
        return _compute_hyperliquid_real_pnl(hl_export_path, bot_start_time)

    now = time.time()
    if _REALPNL_CACHE['value'] is not None and (now - _REALPNL_CACHE['ts']) < _realpnl_cache_ttl():
        return _REALPNL_CACHE['value']

    result = _compute_hyperliquid_real_pnl(hl_export_path, bot_start_time)
    # Cache successful computations only; leave None uncached so a transient
    # missing export is retried next tick rather than pinned for the whole TTL.
    if result is not None:
        _REALPNL_CACHE['value'] = result
        _REALPNL_CACHE['ts'] = now
    return result


def _compute_hyperliquid_real_pnl(hl_export_path: Path = None, bot_start_time: str = None):
    """
    Calculate real P&L from Hyperliquid trade export

    Args:
        hl_export_path: Path to Hyperliquid trade_history CSV export (if None, looks in Downloads)
        bot_start_time: When bot started trading (ISO format). If None, reads from bot_status.json

    Returns:
        dict with real statistics or None if export not found
    """
    try:
        # Get bot start time from bot_status.json if not provided
        if bot_start_time is None:
            import json
            status_file = Path("data/bot_status.json")
            # Fallback start time comes from config (was hardcoded '2025-11-15').
            try:
                import config_live
                default_start = getattr(config_live, 'DEFAULT_BOT_START_TIME', '2025-01-01 00:00:00')
            except Exception:
                default_start = '2025-01-01 00:00:00'
            if status_file.exists():
                with open(status_file, 'r') as f:
                    status = json.load(f)
                    bot_start_time = status.get('bot_start_time', default_start)
            else:
                bot_start_time = default_start  # No status file -> inclusive fallback
        
        # Try to find most recent Hyperliquid export
        if hl_export_path is None:
            import os
            downloads = Path(os.path.expanduser("~/Downloads"))
            # Look for trade_history files
            exports = list(downloads.glob("trade_history*.csv"))
            if not exports:
                return None
            # Use most recent
            hl_export_path = max(exports, key=lambda p: p.stat().st_mtime)
        
        if not hl_export_path.exists():
            return None
        
        # Load Hyperliquid export
        hl_df = pd.read_csv(hl_export_path)
        hl_df['time'] = pd.to_datetime(hl_df['time'])
        
        # Filter from bot start
        bot_start = pd.to_datetime(bot_start_time)
        bot_period = hl_df[hl_df['time'] >= bot_start].copy()
        
        # Get close trades only (actual P&L)
        closes = bot_period[bot_period['dir'].str.contains('Close', na=False)].copy()
        
        if len(closes) == 0:
            return None
        
        # Calculate real statistics
        total_pnl = bot_period['closedPnl'].sum()  # Includes open fees
        wins = closes[closes['closedPnl'] > 0]
        losses = closes[closes['closedPnl'] <= 0]
        
        return {
            'total_trades': len(closes),
            'winning_trades': len(wins),
            'losing_trades': len(losses),
            'cumulative_pnl': total_pnl,
            'win_rate': (len(wins) / len(closes) * 100) if len(closes) > 0 else 0,
            'avg_win': wins['closedPnl'].mean() if len(wins) > 0 else 0,
            'avg_loss': losses['closedPnl'].mean() if len(losses) > 0 else 0,
            'max_win': closes['closedPnl'].max(),
            'max_loss': closes['closedPnl'].min(),
            'export_file': str(hl_export_path.name),
            'hl_df': bot_period  # Return full dataframe for time-based calculations
        }
    except Exception:
        return None




def print_running_statistics(trades_file: Path, df_trades=None):
    """
    Display running statistics with cumulative PnL and win/loss ratio
    Shows both bot's calculated P&L and Hyperliquid's real P&L (if available)

    Args:
        trades_file: Path to live_trades.csv
        df_trades: Optional pre-loaded DataFrame. When provided (e.g. the engine's
            cached trades frame), avoids re-reading the CSV — print_summary already
            loaded it earlier in the same tick.
    """
    if df_trades is None and not trades_file.exists():
        return

    try:
        if df_trades is None:
            df_trades = pd.read_csv(trades_file)
        if len(df_trades) == 0:
            return
        
        # Calculate bot's statistics
        total_trades = len(df_trades)
        winning_trades = len(df_trades[df_trades['pnl'] > 0])
        losing_trades = len(df_trades[df_trades['pnl'] < 0])
        break_even_trades = len(df_trades[df_trades['pnl'] == 0])
        
        cumulative_pnl = df_trades['pnl'].sum()
        avg_win = df_trades[df_trades['pnl'] > 0]['pnl'].mean() if winning_trades > 0 else 0
        avg_loss = df_trades[df_trades['pnl'] < 0]['pnl'].mean() if losing_trades > 0 else 0
        max_win = df_trades['pnl'].max()
        max_loss = df_trades['pnl'].min()
        win_rate = (winning_trades / total_trades) * 100 if total_trades > 0 else 0
        
        # Try to get real Hyperliquid P&L
        real_stats = get_hyperliquid_real_pnl()
        
        print("\n📊 RUNNING STATISTICS")
        
        if real_stats:
            # Show real Hyperliquid stats (primary)
            print(f"   💵 REAL P&L (Hyperliquid): ${real_stats['cumulative_pnl']:,.2f}")
            print(f"   Total Trades: {real_stats['total_trades']} | Win Rate: {real_stats['win_rate']:.1f}% ({real_stats['winning_trades']}W/{real_stats['losing_trades']}L)")
            print(f"   Avg Win: ${real_stats['avg_win']:,.2f} | Avg Loss: ${real_stats['avg_loss']:,.2f}")
            print(f"   Best Trade: ${real_stats['max_win']:,.2f} | Worst Trade: ${real_stats['max_loss']:,.2f}")
            print(f"   📁 Source: {real_stats['export_file']}")
        else:
            # Fallback to bot's statistics with warning
            print(f"   Total Trades: {total_trades} | Win Rate: {win_rate:.1f}% ({winning_trades}W/{losing_trades}L/{break_even_trades}=)")
            print(f"   Cumulative PnL: ${cumulative_pnl:,.2f} | Avg Win: ${avg_win:,.2f} | Avg Loss: ${avg_loss:,.2f}")
            print(f"   Best Trade: ${max_win:,.2f} | Worst Trade: ${max_loss:,.2f}")
            print("   ⚠️  Note: Bot-calculated P&L only. Export Hyperliquid trades for accurate stats.")
        
    except Exception as e:
        print(f"  ⚠️ Error calculating statistics: {e}")


def print_live_mode_warning(base_margin: float, max_positions: int, max_leverage: int, 
                           take_profit_pct: float, stop_loss_pct: float, daily_loss_limit: float):
    """
    Display LIVE MODE warning banner with configuration
    
    Args:
        base_margin: Base margin in USD
        max_positions: Maximum concurrent positions
        max_leverage: Maximum leverage allowed
        take_profit_pct: Take profit percentage
        stop_loss_pct: Stop loss percentage
        daily_loss_limit: Daily loss limit in USD
    """
    print("_" * 80)
    print(ASCII_LIVE_MODE)
    print(f"Margin: ${base_margin} | Max Pos: {max_positions} | Lev: {max_leverage}x | TP/SL: {take_profit_pct}%/{stop_loss_pct}% | Loss Limit: ${daily_loss_limit}".center(80))
    print("_" * 80)


# ============================================================================
# PREVIEW/DEMO FUNCTION (for testing)
# ============================================================================

def preview_all_displays():
    """
    Preview all display functions with mock data
    Useful for testing formatting changes
    """
    print("\n" + "="*120)
    print("DISPLAY UTILITIES PREVIEW - Mock Data".center(120))
    print("="*120)
    
    # 1. Signals Table
    mock_signals = [
        {
            'signal_type': 'BUY',
            'wallet_address': '0x1a2e6afa3459bc17438a93c38ae646f41ce78421',
            'coin': 'BTC',
            'direction': 'LONG',
            'size': 0.0025,
            'leverage': 5,
            'entry_price': 89234.50,
            'position_value': 1115.43
        },
        {
            'signal_type': 'SELL',
            'wallet_address': '0xc5ed45015c4e2a4d0c8cc74b8b66c1b6e5c77d9e',
            'coin': 'ETH',
            'direction': 'SHORT',
            'size': 0.15,
            'leverage': 3,
            'entry_price': 3245.75,
            'position_value': 145.56
        }
    ]
    print_signals_table(mock_signals)
    
    # 2. Portfolio Table
    mock_account = {
        'account_value': 259.87,
        'total_margin_used': 10.83
    }
    mock_positions = {
        'pos_1': {'coin': 'BTC', 'direction': 'LONG'},
        'pos_2': {'coin': 'ETH', 'direction': 'SHORT'},
        'pos_3': {'coin': 'HYPE', 'direction': 'LONG'}
    }
    mock_portfolio = {
        'realized_pnl': 0.00,
        'unrealized_pnl': 0.00
    }
    print_portfolio_table(mock_account, mock_positions, mock_portfolio, -0.15)
    
    # 3. Status Table (without real data, will show "No trades yet")
    print_status_table(Path("data/live_trades.csv"), datetime.now())
    
    # 4. Live Mode Warning
    print("\n")
    print_live_mode_warning(11, 15, 5, 5.0, 3.0, 50.0)
    
    print("\n" + "="*120)


def print_wallet_polling_table(wallet_data: List[Dict], min_signal_value: float = 1000.0):
    """
    Display wallet polling status in a compact table - one line per wallet
    Shows only active wallets (with positions or signals), with performance and top holdings
    
    Args:
        wallet_data: List of dicts with keys:
                     - address: wallet address
                     - positions: number of open positions
                     - account_value: trader's total account value
                     - total_exposure: sum of all position values
                     - signals: list of signals detected for this wallet
                     - blocked: boolean if wallet is blocked
                     - current_positions: dict of current positions (optional)
        min_signal_value: Minimum signal value threshold for validation
    """
    if not wallet_data:
        return
    
    # Separate active and idle wallets
    active_wallets = []
    idle_count = 0
    blocked_count = 0
    
    for data in wallet_data:
        if data['blocked']:
            blocked_count += 1
        elif data['positions'] > 0 or data.get('signals', []):
            active_wallets.append(data)
        else:
            idle_count += 1
    
    # Value-only filter (skin disabled)
    try:
        import config_live as config
    except Exception:
        class config:
            MIN_SIGNAL_VALUE_USD = 1000.0
    min_skin_pct = 0
    
    if active_wallets:
        print("\n" + "="*200)
        print(f"{'#':<4} {'Wallet':<14} {'Pos':<4} {'Signals':<18} {'Top Holdings':<35} {'Exposure':<12} {'Margin':<12} {'Skin%':<8} {'Criteria':<12} {'Status':<12}")
        print("-"*200)
        
        for i, data in enumerate(active_wallets, 1):
            wallet_address = data['address']
            wallet_short = f"{wallet_address[:6]}...{wallet_address[-4:]}"
            
            # Create clickable terminal link
            url = f"https://apexliquid.bot/detail?address={wallet_address}"
            wallet_link = f"\033]8;;{url}\033\\{wallet_short}\033]8;;\033\\"
            
            # Position count
            pos_count = data['positions']
            
            # Signals summary
            signals = data.get('signals', [])
            if signals:
                buy_signals = sum(1 for s in signals if s['signal_type'] == 'BUY')
                sell_signals = sum(1 for s in signals if s['signal_type'] == 'SELL')
                total_signals = len(signals)
                
                # Base counts
                if total_signals == 1:
                    s = signals[0]
                    emoji = "🟢" if s.get('signal_type') == 'BUY' else "🔴"
                    coin = s.get('coin', '')
                    direction = s.get('direction', '')
                    signal_str = f"{emoji}1 {coin} {direction}"
                else:
                    parts = []
                    if buy_signals > 0:
                        parts.append(f"🟢{buy_signals}")
                    if sell_signals > 0:
                        parts.append(f"🔴{sell_signals}")
                    signal_str = " ".join(parts) if parts else "-"
            else:
                signal_str = "-"
            
            # Top 5 holdings (from current_positions if available)
            top_holdings_str = "-"
            current_positions = data.get('current_positions', {})
            if current_positions:
                # Sort by position value, take top 5
                sorted_positions = sorted(
                    current_positions.items(),
                    key=lambda x: x[1].get('position_value', 0),
                    reverse=True
                )[:5]
                holdings = [f"{coin}" for coin, pos in sorted_positions]
                top_holdings_str = ", ".join(holdings) if holdings else "-"
            
            # Exposure
            total_exposure = data['total_exposure']
            exposure_str = f"${total_exposure:,.0f}" if total_exposure > 0 else "-"
            
            # Margin (unleveraged capital) and Skin in game % - calculate from current positions
            max_unleveraged = 0
            skin_pct = 0
            if current_positions and data['account_value'] > 0:
                # Get max unleveraged position value from current positions
                for coin, pos in current_positions.items():
                    unleveraged = pos.get('size', 0) * pos.get('entry_price', 0)
                    max_unleveraged = max(max_unleveraged, unleveraged)
                skin_pct = (max_unleveraged / data['account_value'] * 100) if data['account_value'] > 0 else 0
            elif signals and data['account_value'] > 0:
                # Fallback: Get max unleveraged position value from signals
                max_unleveraged = max(s.get('unleveraged_position_value', 0) for s in signals)
                skin_pct = (max_unleveraged / data['account_value'] * 100) if data['account_value'] > 0 else 0
            
            margin_str = f"${max_unleveraged:,.0f}" if max_unleveraged > 0 else "-"
            skin_str = f"{skin_pct:.1f}%" if skin_pct > 0 else "-"
            
            # Criteria check (value OR skin% - either passes)
            criteria_str = "-"
            if signals:
                max_signal_value = max(s.get('position_value', 0) for s in signals)
                passes_value = max_signal_value >= min_signal_value
                if passes_value:
                    criteria_str = "✅ PASS"
                else:
                    criteria_str = "❌ Value"
            
            # Status
            if data['blocked']:
                status_str = "⛔ Blocked"
            elif signals:
                status_str = "🔔 Signal"
            elif pos_count > 0:
                status_str = "✅ Active"
            else:
                status_str = "💤 Idle"
            
            print(f"{i:<4} {wallet_link:<14} {pos_count:<4} {signal_str:<18} {top_holdings_str:<35} {exposure_str:<12} {margin_str:<12} {skin_str:<8} {criteria_str:<12} {status_str:<12}")
        
        print("="*200)
    
    # Summary line
    total_wallets = len(wallet_data)
    print(f"\n📊 Summary: {len(active_wallets)} active | {blocked_count} blocked | {idle_count} idle | {total_wallets} total")


if __name__ == "__main__":
    # Run preview when executed directly
    preview_all_displays()
