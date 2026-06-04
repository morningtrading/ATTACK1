#!/usr/bin/env python3
"""
🛡️ Safety Monitor - Independent Position Protection Thread
⚠️ CRITICAL SAFETY SYSTEM ⚠️

Independent daemon thread that continuously monitors all positions
and force-closes any that breach hard stop loss limits.

This runs separately from the main bot loop and cannot be affected by
main loop errors, hangs, or failures.
"""

import time
import threading
from datetime import datetime
from pathlib import Path
from typing import Optional
import config_live as config


class SafetyMonitor:
    """Independent safety monitor for position protection"""
    
    def __init__(self, hl_instance, positions_lock, log_dir: Path = None):
        """
        Initialize safety monitor
        
        Args:
            hl_instance: HyperliquidLive instance for exchange access
            positions_lock: Threading lock for position state access
            log_dir: Directory for safety logs (default: DATA_DIR)
        """
        self.hl = hl_instance
        self.positions_lock = positions_lock
        
        # Safety configuration
        self.enabled = getattr(config, 'SAFETY_MONITOR_ENABLED', True)
        self.check_interval = getattr(config, 'SAFETY_MONITOR_INTERVAL', 30)
        self.hard_sl_pct = getattr(config, 'SAFETY_HARD_SL_PCT', 1.5)
        
        # Logging
        if log_dir is None:
            log_dir = config.DATA_DIR
        self.log_file = log_dir / "safety_monitor.log"
        
        # Thread control
        self.running = False
        self.thread = None
        
        # Stats
        self.check_count = 0
        self.force_close_count = 0
        self.last_check_time = None
        
    def log(self, message: str, level: str = "INFO"):
        """Write to safety monitor log file"""
        timestamp = datetime.now().strftime("%Y-%m-%d %H:%M:%S")
        log_entry = f"[{timestamp}] [{level}] {message}\n"
        
        try:
            with open(self.log_file, 'a') as f:
                f.write(log_entry)
        except Exception as e:
            print(f"⚠️  Safety Monitor: Could not write to log: {e}")
    
    def start(self):
        """Start the safety monitor thread"""
        if not self.enabled:
            self.log("Safety monitor is DISABLED in config", "WARNING")
            return
        
        if self.running:
            self.log("Safety monitor already running", "WARNING")
            return
        
        self.running = True
        self.thread = threading.Thread(target=self._run_loop, daemon=True)
        self.thread.start()
        
        self.log("🛡️ Safety Monitor STARTED", "INFO")
        self.log(f"   Check interval: {self.check_interval}s", "INFO")
        self.log(f"   Hard SL limit: {self.hard_sl_pct}%", "INFO")
        print(f"🛡️ Safety Monitor: Active (checking every {self.check_interval}s)")
    
    def stop(self):
        """Stop the safety monitor thread"""
        if not self.running:
            return
        
        self.running = False
        if self.thread:
            self.thread.join(timeout=5.0)
        
        self.log(f"Safety Monitor STOPPED (checks: {self.check_count}, force closes: {self.force_close_count})", "INFO")
        print(f"🛡️ Safety Monitor: Stopped")
    
    def _run_loop(self):
        """Main monitoring loop (runs in separate thread)"""
        self.log("Safety monitor thread started", "INFO")
        
        while self.running:
            try:
                self.check_all_positions()
                self.check_count += 1
                self.last_check_time = datetime.now()
                
            except Exception as e:
                self.log(f"ERROR in safety monitor loop: {type(e).__name__}: {e}", "ERROR")
                import traceback
                self.log(traceback.format_exc(), "ERROR")
            
            # Sleep for check interval
            time.sleep(self.check_interval)
        
        self.log("Safety monitor thread exiting", "INFO")
    
    def check_all_positions(self):
        """Check all positions and force close if SL breached"""
        try:
            # Fetch REAL positions from exchange (not local state)
            user_state = self.hl.info.user_state(self.hl.vault_address)
            asset_positions = user_state.get('assetPositions', [])
            
            if not asset_positions:
                return  # No positions to check
            
            positions_checked = 0
            
            for asset in asset_positions:
                position = asset.get('position', {})
                coin = position.get('coin')
                
                if not coin:
                    continue
                
                # Get position details
                size_str = position.get('szi', '0')
                position_size = float(size_str)
                
                if position_size == 0:
                    continue  # No position
                
                positions_checked += 1
                
                # Calculate current loss %
                entry_price = float(position.get('entryPx', 0))
                unrealized_pnl = float(position.get('unrealizedPnl', 0))
                margin_used = float(position.get('marginUsed', 0))
                
                if margin_used == 0 or entry_price == 0:
                    continue
                
                loss_pct = (unrealized_pnl / margin_used) * 100
                
                # Check if hard SL breached
                if loss_pct <= -self.hard_sl_pct:
                    # CRITICAL: Hard SL breached - force close
                    direction = "LONG" if position_size > 0 else "SHORT"
                    is_long = position_size > 0
                    
                    self.log(f"🚨 HARD SL BREACH: {coin} {direction}", "CRITICAL")
                    self.log(f"   Entry: ${entry_price:.6f}", "CRITICAL")
                    self.log(f"   Loss: {loss_pct:.2f}% (limit: -{self.hard_sl_pct}%)", "CRITICAL")
                    self.log(f"   PnL: ${unrealized_pnl:.2f} on ${margin_used:.2f} margin", "CRITICAL")
                    
                    # Force close position
                    self._force_close_position(coin, abs(position_size), is_long, loss_pct)
                    self.force_close_count += 1
            
            # Silent check unless positions found
            if positions_checked > 0 and self.check_count % 10 == 0:  # Log every 10th check
                self.log(f"Safety check #{self.check_count}: {positions_checked} position(s) monitored", "INFO")
                
        except Exception as e:
            self.log(f"ERROR checking positions: {type(e).__name__}: {e}", "ERROR")
    
    def _force_close_position(self, coin: str, size: float, is_long: bool, loss_pct: float):
        """Force close a position that breached hard SL"""
        try:
            direction = "LONG" if is_long else "SHORT"
            
            print(f"\n🚨 SAFETY MONITOR: Force closing {coin} {direction} (loss: {loss_pct:.2f}%)")
            self.log(f"Attempting force close: {coin} {direction} size={size}", "CRITICAL")
            
            # Use emergency market close
            result = self.hl.market_close(coin, size)
            
            if result and result.get('status') == 'ok':
                self.log(f"✅ Force close successful: {coin}", "CRITICAL")
                print(f"✅ Safety Monitor: {coin} position closed")
            else:
                self.log(f"❌ Force close FAILED: {coin} - Result: {result}", "CRITICAL")
                print(f"❌ CRITICAL: Safety Monitor could not close {coin}!")
                
        except Exception as e:
            self.log(f"❌ EXCEPTION during force close: {type(e).__name__}: {e}", "CRITICAL")
            print(f"❌ CRITICAL: Safety Monitor exception closing {coin}: {e}")
    
    def get_status(self) -> dict:
        """Get safety monitor status"""
        return {
            'enabled': self.enabled,
            'running': self.running,
            'check_count': self.check_count,
            'force_close_count': self.force_close_count,
            'last_check': self.last_check_time.isoformat() if self.last_check_time else None,
            'check_interval': self.check_interval,
            'hard_sl_pct': self.hard_sl_pct
        }


def test_safety_monitor():
    """Test safety monitor initialization"""
    print("Testing Safety Monitor...")
    
    from hyperliquid_live import HyperliquidLive
    import threading
    
    # Initialize Hyperliquid
    hl = HyperliquidLive()
    positions_lock = threading.Lock()
    
    # Create safety monitor
    monitor = SafetyMonitor(hl, positions_lock)
    
    print(f"✅ Safety Monitor created")
    print(f"   Enabled: {monitor.enabled}")
    print(f"   Check interval: {monitor.check_interval}s")
    print(f"   Hard SL: {monitor.hard_sl_pct}%")
    
    # Test log
    monitor.log("Test log entry", "INFO")
    print(f"✅ Log file: {monitor.log_file}")
    
    # Start monitoring
    monitor.start()
    print(f"✅ Safety monitor thread started")
    
    # Run for 10 seconds
    print("Running for 10 seconds...")
    time.sleep(10)
    
    # Stop
    monitor.stop()
    print(f"✅ Safety monitor stopped")
    print(f"   Checks performed: {monitor.check_count}")
    

if __name__ == "__main__":
    test_safety_monitor()
