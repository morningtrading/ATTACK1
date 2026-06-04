"""
Event Logger for Bot Activity
Logs important events to CSV for dashboard display
"""
import csv
import json
from datetime import datetime
from pathlib import Path
from typing import Dict, Any

class EventLogger:
    """Logs bot events to CSV file for dashboard consumption"""
    
    def __init__(self, events_file: Path = Path("data/bot_events.csv")):
        self.events_file = events_file
        self.events_file.parent.mkdir(exist_ok=True)
        
        # Initialize file with headers if it doesn't exist
        if not self.events_file.exists():
            with open(self.events_file, 'w', newline='') as f:
                writer = csv.writer(f)
                writer.writerow(['timestamp', 'event_type', 'severity', 'message', 'details'])
    
    def log_event(self, event_type: str, message: str, severity: str = 'info', details: Dict[str, Any] = None):
        """
        Log an event
        
        Args:
            event_type: Type of event (position_opened, position_closed, error, alert, etc.)
            message: Human-readable message
            severity: info, warning, error, critical
            details: Additional data as dict (will be JSON serialized)
        """
        timestamp = datetime.now().isoformat()
        details_json = json.dumps(details) if details else '{}'
        
        with open(self.events_file, 'a', newline='') as f:
            writer = csv.writer(f)
            writer.writerow([timestamp, event_type, severity, message, details_json])
    
    def log_position_opened(self, coin: str, direction: str, size: float, leverage: int, 
                           margin: float, entry_price: float, wallet: str):
        """Log position opened event"""
        self.log_event(
            'position_opened',
            f"{coin} {direction} opened: {size:.4f} @ ${entry_price:,.2f} ({leverage}x)",
            'info',
            {
                'coin': coin,
                'direction': direction,
                'size': size,
                'leverage': leverage,
                'margin': margin,
                'entry_price': entry_price,
                'wallet': wallet
            }
        )
    
    def log_position_closed(self, coin: str, direction: str, pnl: float, pnl_pct: float, 
                           reason: str, wallet: str):
        """Log position closed event"""
        severity = 'info' if pnl >= 0 else 'warning'
        self.log_event(
            'position_closed',
            f"{coin} {direction} closed: {'+' if pnl >= 0 else ''}{pnl:.2f} ({pnl_pct:+.1f}%) - {reason}",
            severity,
            {
                'coin': coin,
                'direction': direction,
                'pnl': pnl,
                'pnl_pct': pnl_pct,
                'reason': reason,
                'wallet': wallet
            }
        )
    
    def log_trader_blocked(self, wallet: str, reason: str, stats: Dict[str, int]):
        """Log trader auto-blocked event"""
        self.log_event(
            'trader_blocked',
            f"Trader {wallet[:10]}... blocked: {reason}",
            'warning',
            {
                'wallet': wallet,
                'reason': reason,
                'stats': stats
            }
        )
    
    def log_safety_alert(self, alert_type: str, message: str, details: Dict[str, Any] = None):
        """Log safety alert (loss limits, balance warnings)"""
        self.log_event(
            'safety_alert',
            message,
            'critical',
            {'alert_type': alert_type, **(details or {})}
        )
    
    def log_error(self, error_type: str, message: str, details: Dict[str, Any] = None):
        """Log error event"""
        self.log_event(
            'error',
            message,
            'error',
            {'error_type': error_type, **(details or {})}
        )
    
    def log_external_closure(self, position_id: str, coin: str):
        """Log externally closed position"""
        self.log_event(
            'external_closure',
            f"Position {position_id} ({coin}) closed externally",
            'warning',
            {'position_id': position_id, 'coin': coin}
        )
    
    def get_recent_events(self, limit: int = 100, event_type: str = None, 
                         severity: str = None) -> list:
        """
        Get recent events, optionally filtered
        
        Args:
            limit: Maximum number of events to return
            event_type: Filter by event type
            severity: Filter by severity
            
        Returns:
            List of event dicts
        """
        if not self.events_file.exists():
            return []
        
        events = []
        with open(self.events_file, 'r') as f:
            reader = csv.DictReader(f)
            for row in reader:
                # Apply filters
                if event_type and row['event_type'] != event_type:
                    continue
                if severity and row['severity'] != severity:
                    continue
                
                # Parse details JSON
                try:
                    row['details'] = json.loads(row['details'])
                except Exception:
                    row['details'] = {}
                
                events.append(row)
        
        # Return most recent first, limited
        return events[-limit:][::-1]
    
