"""
Bot Status Tracker
Maintains current bot status for dashboard display
"""
import json
from datetime import datetime
from pathlib import Path

class BotStatusTracker:
    """Tracks current bot status"""
    
    def __init__(self, status_file: Path = Path("data/bot_status.json")):
        self.status_file = status_file
        self.status_file.parent.mkdir(exist_ok=True)
        
        # Initialize with default status
        self.status = {
            'state': 'initializing',  # initializing, running, paused, stopped, error
            'last_iteration': None,
            'iteration_count': 0,
            'balance': 0.0,
            'open_positions': 0,
            'daily_pnl': 0.0,
            'last_trade': None,
            'mode': 'BOTH',
            'last_poll_duration': 0.0,  # NEW: Track wallet polling time in seconds
            'errors': [],
            'last_update': datetime.now().isoformat()
        }
    
    def update(self, **kwargs):
        """Update status fields"""
        for key, value in kwargs.items():
            if key in self.status:
                self.status[key] = value
        
        self.status['last_update'] = datetime.now().isoformat()
        self.save()
    
    def set_state(self, state: str, message: str = None):
        """Set bot state with optional message"""
        self.status['state'] = state
        self.status['last_update'] = datetime.now().isoformat()
        
        if message and state == 'error':
            self.add_error(message)
        
        self.save()
    
    def add_error(self, error_message: str):
        """Add error to list (keep last 5)"""
        self.status['errors'].append({
            'timestamp': datetime.now().isoformat(),
            'message': error_message
        })
        # Keep only last 5 errors
        self.status['errors'] = self.status['errors'][-5:]
        self.save()
    
    def update_iteration(self, iteration_count: int):
        """Update iteration info"""
        self.status['iteration_count'] = iteration_count
        self.status['last_iteration'] = datetime.now().isoformat()
        self.save()
    
    def update_financials(self, balance: float, open_positions: int, daily_pnl: float):
        """Update financial info"""
        self.status['balance'] = balance
        self.status['open_positions'] = open_positions
        self.status['daily_pnl'] = daily_pnl
        self.save()
    
    def record_trade(self, coin: str, direction: str, action: str):
        """Record last trade info"""
        self.status['last_trade'] = {
            'coin': coin,
            'direction': direction,
            'action': action,  # 'opened' or 'closed'
            'timestamp': datetime.now().isoformat()
        }
        self.save()
    
    def save(self):
        """Save status to file"""
        with open(self.status_file, 'w') as f:
            json.dump(self.status, f, indent=2)
    
    def load(self) -> dict:
        """Load status from file"""
        if self.status_file.exists():
            try:
                with open(self.status_file, 'r') as f:
                    self.status = json.load(f)
            except Exception:
                pass
        return self.status
    
    def get_status(self) -> dict:
        """Get current status"""
        return self.status
