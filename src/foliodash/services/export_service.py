"""Write CSVs to the exports/ directory."""

import logging
from pathlib import Path

import pandas as pd
from sqlmodel import Session, select

from foliodash.models import (
    AccountSummarySnapshot,
    CashTransaction,
    Dividend,
    MonthlyRollup,
    PositionSnapshot,
    SpendingTransaction,
)

logger = logging.getLogger(__name__)


def _format_timestamp_uk(utc_str: str) -> str:
    """Convert UTC ISO 8601 to UK-readable format: '04 Mar 2026 18:39'."""
    try:
        ts = pd.Timestamp(utc_str)
        if ts.tzinfo is None:
            ts = ts.tz_localize("UTC")
        return ts.tz_convert("Europe/London").strftime("%d %b %Y %H:%M")
    except Exception:
        return utc_str


# Map of filename → (model, sort_column, ascending)
_EXPORTS: list[tuple[str, type, str, bool]] = [
    ("account_summary.csv", AccountSummarySnapshot, "fetched_at_utc", False),
    ("positions.csv", PositionSnapshot, "fetched_at_utc", False),
    ("cash_transactions.csv", CashTransaction, "timestamp_utc", False),
    ("dividends.csv", Dividend, "timestamp_utc", False),
    ("monthly_rollup.csv", MonthlyRollup, "month", False),
    ("spending_transactions.csv", SpendingTransaction, "date", False),
]


def export_all(engine, export_dir: Path) -> list[str]:
    """Export all tables to CSV files. Returns list of written file paths."""
    export_dir.mkdir(parents=True, exist_ok=True)
    written: list[str] = []

    with Session(engine) as session:
        for filename, model, sort_col, ascending in _EXPORTS:
            rows = session.exec(select(model)).all()
            if not rows:
                logger.info("Skipping %s — no data", filename)
                continue

            # Convert to dicts, excluding raw_json/noise columns, formatting timestamps
            records = []
            for row in rows:
                d = row.model_dump()
                d.pop("raw_json", None)
                d.pop("cash_blocked", None)
                for key in ("fetched_at_utc", "timestamp_utc"):
                    if key in d and isinstance(d[key], str) and d[key]:
                        d[key] = _format_timestamp_uk(d[key])
                # Drop currency if it's empty/None
                if "currency" in d and not d["currency"]:
                    d.pop("currency")
                records.append(d)

            df = pd.DataFrame(records)
            if sort_col in df.columns:
                df = df.sort_values(sort_col, ascending=ascending)

            filepath = export_dir / filename
            df.to_csv(filepath, index=False)
            written.append(str(filepath))
            logger.info("Exported %d rows to %s", len(df), filepath)

    return written
