"""SQLModel table definitions for all 6 database tables."""


from sqlmodel import Field, SQLModel


class RawEvent(SQLModel, table=True):
    """Append-only audit log of every API response."""

    __tablename__ = "raw_events"

    id: int | None = Field(default=None, primary_key=True)
    source: str = Field(nullable=False)
    fetched_at_utc: str = Field(nullable=False)
    payload_json: str = Field(nullable=False)


class AccountSummarySnapshot(SQLModel, table=True):
    """One row per sync run capturing account-level balances."""

    __tablename__ = "account_summary_snapshots"

    id: int | None = Field(default=None, primary_key=True)
    fetched_at_utc: str = Field(nullable=False, index=True)
    total_value: float | None = None
    investments_value: float | None = None
    cash_free: float | None = None
    cash_blocked: float | None = None
    ppl: float | None = None
    currency: str | None = None
    raw_json: str = Field(nullable=False)


class PositionSnapshot(SQLModel, table=True):
    """Snapshot of a single position at sync time."""

    __tablename__ = "positions_snapshots"

    id: int | None = Field(default=None, primary_key=True)
    fetched_at_utc: str = Field(nullable=False, index=True)
    instrument_code: str = Field(nullable=False)
    ticker: str | None = None
    name: str | None = None
    quantity: float = Field(nullable=False)
    average_price: float | None = None
    current_price: float | None = None
    market_value: float | None = None
    ppl: float | None = None
    currency: str | None = None
    raw_json: str = Field(nullable=False)


class CashTransaction(SQLModel, table=True):
    """Deduplicated history of deposits, withdrawals, fees, transfers."""

    __tablename__ = "cash_transactions"

    tx_id: str = Field(primary_key=True)
    timestamp_utc: str = Field(nullable=False, index=True)
    type: str = Field(nullable=False)
    amount: float = Field(nullable=False)
    currency: str | None = None
    reference: str | None = None
    raw_json: str = Field(nullable=False)


class Dividend(SQLModel, table=True):
    """Deduplicated dividend payment history."""

    __tablename__ = "dividends"

    dividend_id: str = Field(primary_key=True)
    timestamp_utc: str = Field(nullable=False, index=True)
    instrument_code: str = Field(nullable=False)
    ticker: str | None = None
    amount: float = Field(nullable=False)
    currency: str | None = None
    withholding_tax: float | None = None
    raw_json: str = Field(nullable=False)


class SpendingTransaction(SQLModel, table=True):
    """Bank spending transactions imported from PDF statements."""

    __tablename__ = "spending_transactions"

    tx_id: str = Field(primary_key=True)
    date: str = Field(nullable=False, index=True)
    description: str = Field(nullable=False)
    amount: float = Field(nullable=False)
    balance: float | None = None
    category: str | None = None
    source: str = Field(nullable=False)


class MonthlyRollup(SQLModel, table=True):
    """Computed monthly aggregates, fully regenerated on each rollup run."""

    __tablename__ = "monthly_rollup"

    month: str = Field(primary_key=True)
    contributions: float = Field(nullable=False)
    withdrawals: float = Field(nullable=False)
    fees: float = Field(nullable=False)
    dividends: float = Field(nullable=False)
    month_end_total_value: float | None = None
    month_end_investments_value: float | None = None
    month_end_cash: float | None = None
    net_contribution: float = Field(nullable=False)
