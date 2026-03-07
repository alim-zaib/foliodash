"""Upsert deduplication and deterministic ID hashing tests."""

import json

from sqlmodel import Session, select

from foliodash.models import CashTransaction, Dividend
from foliodash.services.sync_service import _deterministic_id


class TestDeterministicId:
    """Test the deterministic hash ID generation."""

    def test_same_inputs_same_hash(self):
        """Identical inputs produce identical hashes."""
        id1 = _deterministic_id("2025-01-15T10:00:00Z", "500.0", "GBP", "DEPOSIT", "ref1")
        id2 = _deterministic_id("2025-01-15T10:00:00Z", "500.0", "GBP", "DEPOSIT", "ref1")
        assert id1 == id2

    def test_different_inputs_different_hash(self):
        """Different inputs produce different hashes."""
        id1 = _deterministic_id("2025-01-15T10:00:00Z", "500.0", "GBP", "DEPOSIT", "ref1")
        id2 = _deterministic_id("2025-01-15T10:00:00Z", "500.0", "GBP", "WITHDRAWAL", "ref1")
        assert id1 != id2

    def test_hash_length(self):
        """Hash is 16 characters long."""
        h = _deterministic_id("a", "b", "c")
        assert len(h) == 16


class TestUpsertIdempotency:
    """Test that upserting the same record doesn't create duplicates."""

    def test_cash_transaction_upsert(self, in_memory_engine):
        """Inserting the same transaction twice results in one row."""
        tx = CashTransaction(
            tx_id="tx-001",
            timestamp_utc="2025-01-15T10:00:00Z",
            type="DEPOSIT",
            amount=500.00,
            currency="GBP",
            reference="Bank transfer",
            raw_json=json.dumps({"id": "tx-001"}),
        )

        # Insert first time
        with Session(in_memory_engine) as session:
            session.merge(tx)
            session.commit()

        # Insert second time (upsert)
        with Session(in_memory_engine) as session:
            tx2 = CashTransaction(
                tx_id="tx-001",
                timestamp_utc="2025-01-15T10:00:00Z",
                type="DEPOSIT",
                amount=500.00,
                currency="GBP",
                reference="Bank transfer",
                raw_json=json.dumps({"id": "tx-001"}),
            )
            session.merge(tx2)
            session.commit()

        # Verify only one row
        with Session(in_memory_engine) as session:
            rows = session.exec(select(CashTransaction)).all()
            assert len(rows) == 1
            assert rows[0].tx_id == "tx-001"

    def test_dividend_upsert(self, in_memory_engine):
        """Inserting the same dividend twice results in one row."""
        div = Dividend(
            dividend_id="div-001",
            timestamp_utc="2025-01-31T08:00:00Z",
            instrument_code="AAPL_US_EQ",
            ticker="AAPL_US_EQ",
            amount=5.25,
            currency="USD",
            withholding_tax=0.79,
            raw_json=json.dumps({"id": "div-001"}),
        )

        with Session(in_memory_engine) as session:
            session.merge(div)
            session.commit()

        with Session(in_memory_engine) as session:
            div2 = Dividend(
                dividend_id="div-001",
                timestamp_utc="2025-01-31T08:00:00Z",
                instrument_code="AAPL_US_EQ",
                ticker="AAPL_US_EQ",
                amount=5.25,
                currency="USD",
                withholding_tax=0.79,
                raw_json=json.dumps({"id": "div-001"}),
            )
            session.merge(div2)
            session.commit()

        with Session(in_memory_engine) as session:
            rows = session.exec(select(Dividend)).all()
            assert len(rows) == 1

    def test_upsert_updates_values(self, in_memory_engine):
        """Upsert with changed amount updates the existing row."""
        with Session(in_memory_engine) as session:
            tx = CashTransaction(
                tx_id="tx-update",
                timestamp_utc="2025-01-15T10:00:00Z",
                type="DEPOSIT",
                amount=500.00,
                currency="GBP",
                reference="Original",
                raw_json="{}",
            )
            session.merge(tx)
            session.commit()

        with Session(in_memory_engine) as session:
            tx2 = CashTransaction(
                tx_id="tx-update",
                timestamp_utc="2025-01-15T10:00:00Z",
                type="DEPOSIT",
                amount=600.00,
                currency="GBP",
                reference="Updated",
                raw_json="{}",
            )
            session.merge(tx2)
            session.commit()

        with Session(in_memory_engine) as session:
            rows = session.exec(select(CashTransaction)).all()
            assert len(rows) == 1
            assert rows[0].amount == 600.00
            assert rows[0].reference == "Updated"

    def test_multiple_distinct_transactions(self, in_memory_engine):
        """Multiple different transactions each get their own row."""
        with Session(in_memory_engine) as session:
            for i in range(5):
                tx = CashTransaction(
                    tx_id=f"tx-{i:03d}",
                    timestamp_utc=f"2025-01-{15 + i}T10:00:00Z",
                    type="DEPOSIT",
                    amount=100.0 * (i + 1),
                    currency="GBP",
                    raw_json="{}",
                )
                session.merge(tx)
            session.commit()

        with Session(in_memory_engine) as session:
            rows = session.exec(select(CashTransaction)).all()
            assert len(rows) == 5
