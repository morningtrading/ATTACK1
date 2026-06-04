"""
Filter Statistics Tracker
Tracks signal filtering reasons for dashboard display
"""
import json
from datetime import datetime
from pathlib import Path

class FilterStatsTracker:
    """Tracks signal filtering statistics"""
    
    def __init__(self, stats_file: Path = Path("data/filter_stats.json")):
        self.stats_file = stats_file
        self.stats_file.parent.mkdir(exist_ok=True)
        
        # Initialize stats
        self.daily_stats = self.load_stats()
    
    def load_stats(self) -> dict:
        """Load existing stats or create new"""
        if self.stats_file.exists():
            try:
                with open(self.stats_file, 'r') as f:
                    data = json.load(f)
                    # Check if it's today's stats
                    if data.get('date') == datetime.now().strftime('%Y-%m-%d'):
                        return data
            except Exception:
                pass
        
        # Return new stats for today
        return {
            'date': datetime.now().strftime('%Y-%m-%d'),
            'total_signals': 0,
            'positions_opened': 0,
            'filters': {
                'blocked_coin': 0,
                'blocked_wallet': 0,
                'low_value': 0,
                'low_margin': 0,
                'scalper': 0,
                'cooldown': 0,
                'max_positions_wallet': 0,
                'max_positions_coin': 0,
                'max_margin': 0,
                'mode_filter': 0,
                'other': 0
            }
        }
    
    def save_stats(self):
        """Save stats to file"""
        with open(self.stats_file, 'w') as f:
            json.dump(self.daily_stats, f, indent=2)
    
    def record_signal(self):
        """Record a signal received"""
        self.daily_stats['total_signals'] += 1
        self.save_stats()
    
    def record_position_opened(self):
        """Record a position opened"""
        self.daily_stats['positions_opened'] += 1
        self.save_stats()
    
    def record_filter(self, filter_reason: str):
        """
        Record a signal filtered
        
        Args:
            filter_reason: One of the predefined filter reasons
        """
        if filter_reason in self.daily_stats['filters']:
            self.daily_stats['filters'][filter_reason] += 1
        else:
            self.daily_stats['filters']['other'] += 1
        self.save_stats()
    
    def get_stats(self) -> dict:
        """Get current stats"""
        return self.daily_stats
    
