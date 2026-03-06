"""Computes monthly_rollup from cash_transactions, dividends, and snapshots."""

import logging
from datetime import datetime

import pandas as pd
from sqlmodel import Session, select

from foliodash.models import (
    AccountSummarySnapshot,
    CashTransaction,
    Dividend,
    MonthlyRollup,
)

logger = logging.getLogger(__name__)


def _to_local_month(utc_timestamp: str, tz: str) -> str:
    """Convert a UTC ISO timestamp to YYYY-MM in the given timezone."""
    ts = pd.Timestamp(utc_timestamp)
    # If already tz-aware (e.g. ends with Z or +00:00), just convert; otherwise localize first
    if ts.tzinfo is None:
        ts = ts.tz_localize("UTC")
    return ts.tz_convert(tz).strftime("%Y-%m")


def compute_rollup(engine, timezone: str = "Europe/London") -> int:
    """Recompute monthly_rollup table from scratch. Returns number of months."""
    with Session(engine) as session:
        # Load all cash transactions
        transactions = session.exec(select(CashTransaction)).all()
        dividends = session.exec(select(Dividend)).all()
        snapshots = session.exec(select(AccountSummarySnapshot)).all()

        # Delete all existing rollup rows
        existing = session.exec(select(MonthlyRollup)).all()
        for row in existing:
            session.delete(row)
        session.flush()

        # Collect all months from transactions and dividends
        months: set[str] = set()

        tx_by_month: dict[str, list[CashTransaction]] = {}
        for tx in transactions:
            m = _to_local_month(tx.timestamp_utc, timezone)
            months.add(m)
            tx_by_month.setdefault(m, []).append(tx)

        div_by_month: dict[str, list[Dividend]] = {}
        for div in dividends:
            m = _to_local_month(div.timestamp_utc, timezone)
            months.add(m)
            div_by_month.setdefault(m, []).append(div)

        # Also include months from snapshots
        snap_by_month: dict[str, list[AccountSummarySnapshot]] = {}
        for snap in snapshots:
            m = _to_local_month(snap.fetched_at_utc, timezone)
            months.add(m)
            snap_by_month.setdefault(m, []).append(snap)

        # Fill in any missing months between earliest and latest
        if months:
            all_months_sorted = sorted(months)
            first = all_months_sorted[0]
            last = all_months_sorted[-1]
            y1, m1 = int(first[:4]), int(first[5:7])
            y2, m2 = int(last[:4]), int(last[5:7])
            y, m = y1, m1
            while (y, m) <= (y2, m2):
                months.add(f"{y:04d}-{m:02d}")
                m += 1
                if m > 12:
                    m = 1
                    y += 1

        # Build a sorted list of snapshots for the month-end lookup
        sorted_snapshots = sorted(snapshots, key=lambda s: s.fetched_at_utc)

        for month in sorted(months):
            # Parse month boundaries
            year, mon = int(month[:4]), int(month[5:7])
            next_month_start = datetime(year + 1, 1, 1) if mon == 12 else datetime(year, mon + 1, 1)

            # Contributions: sum of DEPOSIT amounts (positive)
            month_txs = tx_by_month.get(month, [])
            contributions = sum(tx.amount for tx in month_txs if tx.type == "DEPOSIT")

            # Withdrawals: sum of abs(WITHDRAWAL amounts) — stored negative in DB
            withdrawals = sum(abs(tx.amount) for tx in month_txs if tx.type == "WITHDRAWAL")

            # Fees: sum of abs(FEE amounts) — stored negative in DB
            fees = sum(abs(tx.amount) for tx in month_txs if tx.type == "FEE")

            # Dividends: sum of net amounts
            month_divs = div_by_month.get(month, [])
            dividends_total = sum(d.amount for d in month_divs)

            # Month-end snapshot: latest snapshot at or before end of month
            # Convert next_month_start to a UTC-aware boundary for comparison
            month_end_utc = (
                pd.Timestamp(next_month_start).tz_localize(timezone).tz_convert("UTC").isoformat()
            )

            best_snap = None
            for snap in sorted_snapshots:
                if snap.fetched_at_utc < month_end_utc:
                    best_snap = snap

            net_contribution = contributions - withdrawals - fees

            rollup = MonthlyRollup(
                month=month,
                contributions=contributions,
                withdrawals=withdrawals,
                fees=fees,
                dividends=dividends_total,
                month_end_total_value=best_snap.total_value if best_snap else None,
                month_end_investments_value=best_snap.investments_value if best_snap else None,
                month_end_cash=best_snap.cash_free if best_snap else None,
                net_contribution=net_contribution,
            )
            session.add(rollup)

        session.commit()
        return len(months)
