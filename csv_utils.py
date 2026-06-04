"""
CSV Validation Utilities
Provides safe wrappers for CSV read/write operations with schema validation
"""
import pandas as pd
from pathlib import Path
from typing import List, Optional


class CSVValidationError(Exception):
    """Raised when CSV validation fails"""
    pass


def safe_csv_append(
    df: pd.DataFrame, 
    filepath: Path, 
    expected_columns: List[str],
    validate_schema: bool = True
) -> None:
    """
    Safely append DataFrame to CSV with validation
    
    Args:
        df: DataFrame to append
        filepath: Path to CSV file
        expected_columns: List of expected column names
        validate_schema: Whether to validate column match (default: True)
    
    Raises:
        CSVValidationError: If column count or names don't match
    """
    if validate_schema:
        # Check column count
        if len(df.columns) != len(expected_columns):
            raise CSVValidationError(
                f"Column count mismatch for {filepath.name}: "
                f"got {len(df.columns)}, expected {len(expected_columns)}"
            )
        
        # Check column names
        if list(df.columns) != expected_columns:
            raise CSVValidationError(
                f"Column names mismatch for {filepath.name}: "
                f"got {list(df.columns)}, expected {expected_columns}"
            )
    
    # Reorder columns to match expected schema
    df = df[expected_columns]

    filepath = Path(filepath)

    # Guard against header/schema drift. We append with header=False, so if the
    # on-disk header has a different column set than expected_columns (e.g. the
    # schema gained columns after the file was first created), the appended rows
    # silently misalign and corrupt the file — which then breaks every later
    # read (observed as a LossySetitemError when marking a position 'closed').
    # Reconcile first: migrate existing rows to the current schema by name.
    if filepath.exists() and filepath.stat().st_size > 0:
        existing_header = pd.read_csv(filepath, nrows=0).columns.tolist()
        if existing_header != expected_columns:
            old = pd.read_csv(filepath)
            old.reindex(columns=expected_columns).to_csv(filepath, index=False)
        df.to_csv(filepath, mode='a', header=False, index=False)
    else:
        # New/empty file: write the header so subsequent appends align.
        df.to_csv(filepath, mode='w', header=True, index=False)


def safe_csv_read(
    filepath: Path,
    expected_columns: Optional[List[str]] = None,
    validate_schema: bool = True
) -> pd.DataFrame:
    """
    Safely read CSV with optional schema validation
    
    Args:
        filepath: Path to CSV file
        expected_columns: Optional list of expected column names
        validate_schema: Whether to validate schema (default: True)
    
    Returns:
        DataFrame with validated schema
    
    Raises:
        CSVValidationError: If schema doesn't match expectations
    """
    if not filepath.exists():
        raise CSVValidationError(f"CSV file not found: {filepath}")
    
    df = pd.read_csv(filepath)
    
    if validate_schema and expected_columns:
        # Check column count
        if len(df.columns) != len(expected_columns):
            raise CSVValidationError(
                f"Column count mismatch in {filepath.name}: "
                f"file has {len(df.columns)}, expected {len(expected_columns)}"
            )
        
        # Check column names
        if list(df.columns) != expected_columns:
            raise CSVValidationError(
                f"Column names mismatch in {filepath.name}: "
                f"file has {list(df.columns)}, expected {expected_columns}"
            )
    
    return df


def initialize_csv_with_schema(
    filepath: Path,
    columns: List[str],
    overwrite: bool = False
) -> None:
    """
    Initialize a CSV file with specified schema
    
    Args:
        filepath: Path to CSV file
        columns: List of column names
        overwrite: Whether to overwrite existing file (default: False)
    """
    if filepath.exists() and not overwrite:
        return  # File already exists, don't overwrite
    
    # Create parent directory if needed
    filepath.parent.mkdir(parents=True, exist_ok=True)
    
    # Create empty DataFrame with schema
    df = pd.DataFrame(columns=columns)
    df.to_csv(filepath, index=False)


def validate_csv_integrity(
    filepath: Path,
    expected_columns: List[str],
    sample_size: int = 100
) -> dict:
    """
    Validate CSV file integrity by checking field counts
    
    Args:
        filepath: Path to CSV file
        expected_columns: Expected column names
        sample_size: Number of rows to sample (default: 100)
    
    Returns:
        Dict with validation results
    """
    result = {
        'valid': False,
        'header_count': 0,
        'expected_count': len(expected_columns),
        'issues': [],
        'mismatched_lines': []
    }
    
    if not filepath.exists():
        result['issues'].append("File does not exist")
        return result
    
    try:
        with open(filepath, 'r') as f:
            # Check header
            header = f.readline().strip()
            header_fields = header.split(',')
            result['header_count'] = len(header_fields)
            
            if result['header_count'] != result['expected_count']:
                result['issues'].append(
                    f"Header has {result['header_count']} fields, expected {result['expected_count']}"
                )
            
            # Sample data rows
            for i, line in enumerate(f):
                if i >= sample_size:
                    break
                
                if line.strip():
                    field_count = len(line.strip().split(','))
                    if field_count != result['header_count']:
                        result['mismatched_lines'].append({
                            'line': i + 2,  # +2 because: 1 for header, 1 for 0-indexed
                            'expected': result['header_count'],
                            'found': field_count
                        })
        
        # Mark as valid if no issues found
        result['valid'] = len(result['issues']) == 0 and len(result['mismatched_lines']) == 0
        
    except Exception as e:
        result['issues'].append(f"Error reading file: {str(e)}")
    
    return result


# Schema definitions for all CSV files
CSV_SCHEMAS = {
    'live_wallet_signals.csv': [
        'SignID', 'timestamp', 'wallet_address', 'signal_type', 'coin',
        'direction', 'size', 'leverage', 'entry_price', 'position_value',
        'trader_account_value', 'unleveraged_position_value', 'skin_in_game_pct',
        'margin_type'
    ],
    'live_positions.csv': [
        'position_id', 'wallet_address', 'coin', 'direction',
        'size', 'leverage', 'entry_price', 'margin_used',
        'tp_price', 'sl_price', 'original_sl_price', 'highest_price', 'lowest_price',
        'opened_at', 'status', 'exchange_filled_price', 'exchange_filled_size',
        'position_order_id', 'sl_order_id', 'hard_sl_price', 'sl_verified_at', 'sl_verification_count',
        'pure_mirror', 'source_leverage'
    ],
    'live_trades.csv': [
        'trade_id', 'position_id', 'wallet_address', 'coin',
        'direction', 'size', 'leverage', 'entry_price',
        'exit_price', 'margin_used', 'pnl', 'exit_reason',
        'opened_at', 'closed_at', 'duration_seconds',
        'position_order_id', 'sl_order_id', 'source_leverage'
    ],
    'live_portfolio.csv': [
        'timestamp', 'balance', 'equity', 'margin_used',
        'unrealized_pnl', 'realized_pnl', 'total_trades',
        'open_positions', 'daily_pnl'
    ],
    'live_trader_performance.csv': [
        'wallet_address', 'total_trades', 'winning_trades', 'losing_trades',
        'consecutive_losses', 'total_pnl', 'total_wins_pnl', 'total_losses_pnl',
        'is_blocked', 'last_updated'
    ],
    'paper_positions.csv': [
        'position_id', 'wallet_address', 'coin', 'direction',
        'size', 'leverage', 'entry_price', 'margin_used',
        'tp_price', 'sl_price', 'original_sl_price', 'highest_price', 'lowest_price',
        'opened_at', 'status', 'exchange_filled_price', 'exchange_filled_size',
        'position_order_id', 'sl_order_id', 'hard_sl_price', 'sl_verified_at', 'sl_verification_count',
        'pure_mirror', 'source_leverage'
    ],
    'paper_trades.csv': [
        'trade_id', 'position_id', 'wallet_address', 'coin',
        'direction', 'size', 'leverage', 'entry_price',
        'exit_price', 'margin_used', 'pnl', 'exit_reason',
        'opened_at', 'closed_at', 'duration_seconds',
        'position_order_id', 'sl_order_id', 'source_leverage'
    ],
    'paper_trader_performance.csv': [
        'wallet_address', 'total_trades', 'winning_trades', 'losing_trades',
        'consecutive_losses', 'total_pnl', 'total_wins_pnl', 'total_losses_pnl',
        'is_blocked', 'last_updated'
    ]
}


def get_schema(filename: str) -> List[str]:
    """Get expected schema for a CSV file"""
    if filename not in CSV_SCHEMAS:
        raise ValueError(f"No schema defined for {filename}")
    return CSV_SCHEMAS[filename]
