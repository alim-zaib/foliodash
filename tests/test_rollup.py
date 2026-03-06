"""Monthly rollup computation tests."""


from sqlmodel import Session, select

from foliodash.models import (
    AccountSummarySnapshot,
    CashTransaction,
    Dividend,
    MonthlyRollup,
)
from foliodash.services.rollup_service import compute_rollup


def _seed_data(session: Session) -> None:
    """Seed the database with known test data."""
    # January transactions
    session.add(
        CashTransaction(
            tx_id="tx-001",
            timestamp_utc="2025-01-15T10:00:00Z",
            type="DEPOSIT",
            amount=500.00,
            currency="GBP",
            raw_json="{}",
        )
    )
    session.add(
        CashTransaction(
            tx_id="tx-002",
            timestamp_utc="2025-01-20T14:30:00Z",
            type="DEPOSIT",
            amount=200.00,
            currency="GBP",
            raw_json="{}",
        )
    )
    # February transactions
    session.add(
        CashTransaction(
            tx_id="tx-003",
            timestamp_utc="2025-02-01T09:00:00Z",
            type="WITHDRAWAL",
            amount=-100.00,
            currency="GBP",
            raw_json="{}",
        )
    )
    session.add(
        CashTransaction(
            tx_id="tx-004",
            timestamp_utc="2025-02-15T12:00:00Z",
            type="FEE",
            amount=-1.50,
            currency="GBP",
            raw_json="{}",
        )
    )
    # January dividend
    session.add(
        Dividend(
            dividend_id="div-001",
            timestamp_utc="2025-01-31T08:00:00Z",
            instrument_code="AAPL_US_EQ",
            ticker="AAPL_US_EQ",
            amount=5.25,
            currency="USD",
            raw_json="{}",
        )
    )
    # February dividend
    session.add(
        Dividend(
            dividend_id="div-002",
            timestamp_utc="2025-02-28T08:00:00Z",
            instrument_code="VUSA_EQ",
            ticker="VUSA_EQ",
            amount=12.50,
            currency="GBP",
            raw_json="{}",
        )
    )
    # Account snapshot in January
    session.add(
        AccountSummarySnapshot(
            fetched_at_utc="2025-01-31T18:00:00Z",
            total_value=5500.00,
            investments_value=4000.00,
            cash_free=1500.00,
            cash_blocked=0.00,
            ppl=150.00,
            currency="GBP",
            raw_json="{}",
        )
    )
    # Account snapshot in February
    session.add(
        AccountSummarySnapshot(
            fetched_at_utc="2025-02-28T18:00:00Z",
            total_value=5800.00,
            investments_value=4200.00,
            cash_free=1600.00,
            cash_blocked=0.00,
            ppl=200.00,
            currency="GBP",
            raw_json="{}",
        )
    )
    session.commit()


class TestRollupComputation:
    """Test monthly rollup calculation logic."""

    def test_basic_rollup(self, in_memory_engine):
        """Known transactions produce expected rollup values."""
        with Session(in_memory_engine) as session:
            _seed_data(session)

        month_count = compute_rollup(in_memory_engine, timezone="UTC")
        assert month_count == 2

        with Session(in_memory_engine) as session:
            jan = session.get(MonthlyRollup, "2025-01")
            assert jan is not None
            assert jan.contributions == 700.00  # 500 + 200
            assert jan.withdrawals == 0.00
            assert jan.fees == 0.00
            assert jan.dividends == 5.25
            assert jan.net_contribution == 700.00

            feb = session.get(MonthlyRollup, "2025-02")
            assert feb is not None
            assert feb.contributions == 0.00
            assert feb.withdrawals == 100.00  # abs(-100)
            assert feb.fees == 1.50  # abs(-1.50)
            assert feb.dividends == 12.50
            assert feb.net_contribution == -101.50  # 0 - 100 - 1.50

    def test_rollup_regeneration(self, in_memory_engine):
        """Running rollup twice produces the same results (idempotent)."""
        with Session(in_memory_engine) as session:
            _seed_data(session)

        compute_rollup(in_memory_engine, timezone="UTC")
        compute_rollup(in_memory_engine, timezone="UTC")

        with Session(in_memory_engine) as session:
            rows = session.exec(select(MonthlyRollup)).all()
            assert len(rows) == 2

    def test_empty_database(self, in_memory_engine):
        """Rollup on empty database produces zero months."""
        count = compute_rollup(in_memory_engine, timezone="UTC")
        assert count == 0

    def test_month_end_snapshot(self, in_memory_engine):
        """Rollup picks up the correct month-end snapshot values."""
        with Session(in_memory_engine) as session:
            _seed_data(session)

        compute_rollup(in_memory_engine, timezone="UTC")

        with Session(in_memory_engine) as session:
            jan = session.get(MonthlyRollup, "2025-01")
            assert jan is not None
            assert jan.month_end_total_value == 5500.00
            assert jan.month_end_investments_value == 4000.00
            assert jan.month_end_cash == 1500.00

    def test_timezone_edge_case(self, in_memory_engine):
        """Transaction at UTC 23:30 on March 31 is April in BST (UTC+1)."""
        with Session(in_memory_engine) as session:
            session.add(
                CashTransaction(
                    tx_id="tx-tz-edge",
                    timestamp_utc="2025-03-31T23:30:00Z",
                    type="DEPOSIT",
                    amount=100.00,
                    currency="GBP",
                    raw_json="{}",
                )
            )
            session.commit()

        # In Europe/London, BST starts last Sunday of March.
        # 2025-03-30 is BST start, so March 31 23:30 UTC = April 1 00:30 BST
        compute_rollup(in_memory_engine, timezone="Europe/London")

        with Session(in_memory_engine) as session:
            apr = session.get(MonthlyRollup, "2025-04")
            mar = session.get(MonthlyRollup, "2025-03")
            assert apr is not None
            assert apr.contributions == 100.00
            # March should not exist (only April has data, no gap to fill)
            assert mar is None

    def test_gap_months_filled(self, in_memory_engine):
        """Months with no activity between first and last month are filled with zeroes."""
        with Session(in_memory_engine) as session:
            # January deposit
            session.add(
                CashTransaction(
                    tx_id="tx-gap-jan",
                    timestamp_utc="2025-01-15T10:00:00Z",
                    type="DEPOSIT",
                    amount=500.00,
                    currency="GBP",
                    raw_json="{}",
                )
            )
            # April deposit (gap: Feb and March missing)
            session.add(
                CashTransaction(
                    tx_id="tx-gap-apr",
                    timestamp_utc="2025-04-15T10:00:00Z",
                    type="DEPOSIT",
                    amount=300.00,
                    currency="GBP",
                    raw_json="{}",
                )
            )
            session.commit()

        count = compute_rollup(in_memory_engine, timezone="UTC")
        assert count == 4  # Jan, Feb, Mar, Apr

        with Session(in_memory_engine) as session:
            feb = session.get(MonthlyRollup, "2025-02")
            mar = session.get(MonthlyRollup, "2025-03")
            assert feb is not None
            assert feb.contributions == 0.0
            assert feb.net_contribution == 0.0
            assert mar is not None
            assert mar.contributions == 0.0
