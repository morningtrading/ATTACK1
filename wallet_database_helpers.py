#!/usr/bin/env python3
"""
Helper Functions for Wallet Database
Provides backward-compatible loading functions for both old and new wallet formats
"""

import json
from pathlib import Path
from typing import Dict, List


def load_premium_wallets(wallets_file_path: str = "data/live_trading_wallets.json") -> Dict:
    """
    Load premium wallets from wallet database.
    Supports both old format (premium_wallets key) and new format (v2.0 with wallets dict).
    
    Returns:
        Dict mapping wallet address to premium info {'margin_multiplier', 'reason', 'added_date'}
    """
    try:
        wallets_file = Path(wallets_file_path)
        if not wallets_file.exists():
            return {}
        
        with open(wallets_file, 'r') as f:
            data = json.load(f)
        
        # Check for new format (v2.0)
        if 'version' in data and data.get('version') == '2.0':
            # Extract premium wallets from new structure
            # A wallet is "premium" if status is 'premium' OR if status is 'active' with margin_multiplier >= 2.0
            premium_wallets = {}
            for address, wallet_info in data.get('wallets', {}).items():
                status = wallet_info.get('status', '')
                multiplier = wallet_info.get('margin_multiplier', 1.0)
                if status == 'premium' or (status == 'active' and multiplier >= 2.0):
                    premium_wallets[address] = {
                        'margin_multiplier': multiplier,
                        'reason': wallet_info.get('review', {}).get('review_notes', wallet_info.get('metadata', {}).get('notes', 'Premium wallet')),
                        'added_date': wallet_info.get('added_date', '')
                    }
            return premium_wallets
        else:
            # Old format: use premium_wallets key
            return data.get('premium_wallets', {})
    
    except Exception as e:
        print(f"⚠️  Warning: Could not load premium wallets: {e}")
        return {}


def load_mirror_wallets(wallets_file_path: str = "data/live_trading_wallets.json") -> set:
    """Load addresses of wallets marked pure_mirror=true.

    Pure-mirror wallets bypass TP/SL/trailing in the paper engine — the bot
    just copies entries and follows the source wallet out. Only an emergency
    catastrophic stop (config.MIRROR_EMERGENCY_CLOSE_PCT, default -10%) fires.
    Selected per the WALLETHUNTING backtest (commit 259d86c in WALLETHUNTING):
    managed-copy destroys 85% of available alpha on the shortlist's typical
    swing-trader profile; pure-mirror with a -10% safety net recovers 72%.
    """
    try:
        wallets_file = Path(wallets_file_path)
        if not wallets_file.exists():
            return set()
        with open(wallets_file, 'r') as f:
            data = json.load(f)
        if 'version' not in data or data.get('version') != '2.0':
            return set()
        out = set()
        for address, info in data.get('wallets', {}).items():
            if info.get('pure_mirror') is True and info.get('status') in ('active', 'premium', 'probation'):
                out.add(address.lower())
        return out
    except Exception as e:
        print(f"⚠️  Warning: Could not load mirror wallets: {e}")
        return set()


def load_active_wallets(wallets_file_path: str = "data/live_trading_wallets.json") -> List[str]:
    """
    Load list of active wallet addresses.
    Supports both old format (wallets array) and new format (v2.0 with wallets dict).
    
    Returns:
        List of active wallet addresses (excludes disabled wallets)
    """
    try:
        wallets_file = Path(wallets_file_path)
        if not wallets_file.exists():
            return []
        
        with open(wallets_file, 'r') as f:
            data = json.load(f)
        
        # Check for new format (v2.0)
        if 'version' in data and data.get('version') == '2.0':
            # Extract active and premium wallets (exclude disabled)
            active_wallets = []
            for address, wallet_info in data.get('wallets', {}).items():
                if wallet_info.get('status') in ['active', 'premium', 'probation']:
                    active_wallets.append(address)
            return active_wallets
        else:
            # Old format: use wallets array
            return data.get('wallets', [])
    
    except Exception as e:
        print(f"⚠️  Warning: Could not load active wallets: {e}")
        return []


def load_disabled_wallets(wallets_file_path: str = "data/live_trading_wallets.json") -> List[Dict]:
    """
    Load list of disabled wallets.
    Supports both old format (disabled_wallets array) and new format (v2.0 with wallets dict).
    
    Returns:
        List of disabled wallet info dicts with 'address', 'reason', 'disabled_date'
    """
    try:
        wallets_file = Path(wallets_file_path)
        if not wallets_file.exists():
            return []
        
        with open(wallets_file, 'r') as f:
            data = json.load(f)
        
        # Check for new format (v2.0)
        if 'version' in data and data.get('version') == '2.0':
            # Extract disabled wallets from new structure
            disabled_wallets = []
            for address, wallet_info in data.get('wallets', {}).items():
                if wallet_info.get('status') == 'disabled':
                    disabled_wallets.append({
                        'address': address,
                        'reason': wallet_info.get('review', {}).get('review_notes', wallet_info.get('metadata', {}).get('notes', '')),
                        'disabled_date': wallet_info.get('disabled_date', '')
                    })
            return disabled_wallets
        else:
            # Old format: use disabled_wallets array
            return data.get('disabled_wallets', [])
    
    except Exception as e:
        print(f"⚠️  Warning: Could not load disabled wallets: {e}")
        return []


