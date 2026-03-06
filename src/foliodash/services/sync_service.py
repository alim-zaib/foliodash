"""Orchestrates: fetch T212 endpoints → store raw_events → upsert normalised tables."""

import hashlib
import json
import logging
from dataclasses import dataclass, field
from datetime import UTC, datetime

from sqlmodel import Session

from foliodash.models import (
    AccountSummarySnapshot,
    CashTransaction,
    Dividend,
    PositionSnapshot,
    RawEvent,
)
from foliodash.t212_api import (
    fetch_account_cash,
    fetch_dividends,
    fetch_positions,
    fetch_transactions,
)

logger = logging.getLogger(__name__)


def _utcnow_iso() -> str:
    return datetime.now(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def _deterministic_id(*parts: str) -> str:
    """Generate a deterministic hash ID from concatenated parts."""
    raw = "".join(str(p) for p in parts)
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


@dataclass
class SyncResult:
    """Summary of a sync run."""

    account_cash_ok: bool = False
    positions_count: int = 0
    new_transactions: int = 0
    new_dividends: int = 0
    total_value: float | None = None
    errors: list[str] = field(default_factory=list)


def _store_raw_event(session: Session, source: str, payload: object, fetched_at: str) -> None:
    """Append a raw event to the audit log."""
    event = RawEvent(
        source=source,
        fetched_at_utc=fetched_at,
        payload_json=json.dumps(payload),
    )
    session.add(event)


def _sync_account_cash(client, session: Session, fetched_at: str) -> dict | None:
    """Fetch and store account cash data."""
    data = fetch_account_cash(client)
    if data is None:
        return None

    _store_raw_event(session, "account_cash", data, fetched_at)

    # Parse into account summary snapshot
    cash_free = data.get("free")
    cash_blocked = data.get("blocked")
    ppl = data.get("ppl")
    invested = data.get("invested")

    # Use T212's own "total" field if available, otherwise compute
    total_value = data.get("total")
    if total_value is None and cash_free is not None:
        total_value = cash_free + (cash_blocked or 0) + (invested or 0) + (ppl or 0)

    investments_value = None
    if invested is not None:
        investments_value = invested + (ppl or 0)

    snapshot = AccountSummarySnapshot(
        fetched_at_utc=fetched_at,
        total_value=total_value,
        investments_value=investments_value,
        cash_free=cash_free,
        cash_blocked=cash_blocked,
        ppl=ppl,
        currency=data.get("currency"),
        raw_json=json.dumps(data),
    )
    session.add(snapshot)
    return data


def _sync_positions(client, session: Session, fetched_at: str) -> int:
    """Fetch and store positions snapshot."""
    positions = fetch_positions(client)
    if positions is None:
        return 0

    _store_raw_event(session, "positions", positions, fetched_at)

    for pos in positions:
        quantity = pos.get("quantity", 0)
        current_price = pos.get("currentPrice")
        market_value = None
        if quantity is not None and current_price is not None:
            market_value = quantity * current_price

        snapshot = PositionSnapshot(
            fetched_at_utc=fetched_at,
            instrument_code=pos.get("ticker", "UNKNOWN"),
            ticker=pos.get("ticker"),
            name=pos.get("name"),
            quantity=quantity,
            average_price=pos.get("averagePrice"),
            current_price=current_price,
            market_value=market_value,
            ppl=pos.get("ppl"),
            currency=pos.get("currency"),
            raw_json=json.dumps(pos),
        )
        session.add(snapshot)

    return len(positions)


def _classify_transaction_type(tx: dict) -> str:
    """Map T212 transaction type to our normalized type."""
    raw_type = tx.get("type", "").upper()
    if "DEPOSIT" in raw_type:
        return "DEPOSIT"
    if "WITHDRAWAL" in raw_type:
        return "WITHDRAWAL"
    if "FEE" in raw_type:
        return "FEE"
    if "TRANSFER" in raw_type:
        return "TRANSFER"
    return "OTHER"


def _sync_transactions(client, session: Session, fetched_at: str) -> int:
    """Fetch and upsert cash transactions."""
    items = fetch_transactions(client)
    _store_raw_event(session, "transactions", items, fetched_at)

    count = 0
    for tx in items:
        # Use API-provided id, or generate deterministic hash
        tx_id = str(tx.get("id", "")) or _deterministic_id(
            tx.get("dateTime", ""),
            str(tx.get("amount", "")),
            tx.get("currency", ""),
            tx.get("type", ""),
            tx.get("reference", ""),
        )

        timestamp_utc = tx.get("dateTime", fetched_at)
        tx_type = _classify_transaction_type(tx)

        row = CashTransaction(
            tx_id=tx_id,
            timestamp_utc=timestamp_utc,
            type=tx_type,
            amount=float(tx.get("amount", 0)),
            currency=tx.get("currency"),
            reference=tx.get("reference"),
            raw_json=json.dumps(tx),
        )
        session.merge(row)
        count += 1

    return count


def _sync_dividends(client, session: Session, fetched_at: str) -> int:
    """Fetch and upsert dividends."""
    items = fetch_dividends(client)
    _store_raw_event(session, "dividends", items, fetched_at)

    count = 0
    for div in items:
        dividend_id = str(div.get("id", "")) or _deterministic_id(
            div.get("paidOn", ""),
            str(div.get("amount", "")),
            div.get("currency", ""),
            div.get("ticker", ""),
        )

        row = Dividend(
            dividend_id=dividend_id,
            timestamp_utc=div.get("paidOn", fetched_at),
            instrument_code=div.get("ticker", "UNKNOWN"),
            ticker=div.get("ticker"),
            amount=float(div.get("amount", 0)),
            currency=div.get("currency"),
            withholding_tax=div.get("withholdingTax"),
            raw_json=json.dumps(div),
        )
        session.merge(row)
        count += 1

    return count


def run_sync(client, engine) -> SyncResult:
    """Execute full sync: fetch all endpoints and store data."""
    result = SyncResult()
    fetched_at = _utcnow_iso()

    # Each endpoint syncs in its own transaction for partial-failure resilience
    try:
        with Session(engine) as session:
            data = _sync_account_cash(client, session, fetched_at)
            if data:
                result.account_cash_ok = True
                result.total_value = data.get("total")
            session.commit()
    except Exception as e:
        logger.error("Account cash sync failed: %s", e)
        result.errors.append(f"account_cash: {e}")

    try:
        with Session(engine) as session:
            result.positions_count = _sync_positions(client, session, fetched_at)
            session.commit()
    except Exception as e:
        logger.error("Positions sync failed: %s", e)
        result.errors.append(f"positions: {e}")

    try:
        with Session(engine) as session:
            result.new_transactions = _sync_transactions(client, session, fetched_at)
            session.commit()
    except Exception as e:
        logger.error("Transactions sync failed: %s", e)
        result.errors.append(f"transactions: {e}")

    try:
        with Session(engine) as session:
            result.new_dividends = _sync_dividends(client, session, fetched_at)
            session.commit()
    except Exception as e:
        logger.error("Dividends sync failed: %s", e)
        result.errors.append(f"dividends: {e}")

    return result
