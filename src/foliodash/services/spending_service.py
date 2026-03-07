"""Parses bank statement PDFs and imports spending transactions."""

import hashlib
import logging
import re
from dataclasses import dataclass, field
from pathlib import Path

import fitz  # pymupdf
from sqlmodel import Session

from foliodash.models import SpendingTransaction

logger = logging.getLogger(__name__)

# Month name → number mapping
_MONTHS = {
    "jan": 1,
    "feb": 2,
    "mar": 3,
    "apr": 4,
    "may": 5,
    "jun": 6,
    "jul": 7,
    "aug": 8,
    "sep": 9,
    "oct": 10,
    "nov": 11,
    "dec": 12,
}

# Pattern to match date lines like "27th Jan" or "1st Feb"
_DATE_RE = re.compile(
    r"^(\d{1,2})(?:st|nd|rd|th)\s+(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec)$",
    re.IGNORECASE,
)

# Amount pattern: "4.88" or "2,354.69"
_AMOUNT_RE = re.compile(r"^[\d,]+\.\d{2}$")

# Lines to skip (non-transaction lines that appear in the transactions section)
_SKIP_DESCRIPTIONS = {
    "Balance brought forward from previous statement",
    "Balance carried forward to next statement:",
}


def _parse_amount(s: str) -> float:
    """Parse a number like '2,354.69' into a float."""
    return float(s.replace(",", ""))


def _deterministic_id(date: str, description: str, amount: float, balance: float) -> str:
    """Generate a deterministic hash from transaction fields."""
    raw = f"{date}|{description}|{amount}|{balance}"
    return hashlib.sha256(raw.encode()).hexdigest()[:16]


def _extract_statement_year(text: str) -> int | None:
    """Extract the statement year from header text like 'to 26th Feb 2026'."""
    match = re.search(r"to\s+\d{1,2}(?:st|nd|rd|th)\s+\w+\s+(\d{4})", text)
    if match:
        return int(match.group(1))
    match = re.search(r"\b(20\d{2})\b", text)
    return int(match.group(1)) if match else None


def _extract_statement_period(text: str) -> tuple[str, str] | None:
    """Extract statement period months, e.g. 'Jan' and 'Feb' from header."""
    match = re.search(
        r"(\d{1,2})(?:st|nd|rd|th)\s+(\w+)\s+\d{4}\s+to\s+"
        r"(\d{1,2})(?:st|nd|rd|th)\s+(\w+)\s+(\d{4})",
        text,
    )
    if match:
        return match.group(2).lower()[:3], match.group(4).lower()[:3]
    return None


@dataclass
class ImportResult:
    """Summary of a spending import."""

    total_transactions: int = 0
    new_transactions: int = 0
    income_total: float = 0.0
    spending_total: float = 0.0
    source_file: str = ""
    errors: list[str] = field(default_factory=list)


def parse_santander_pdf(pdf_path: Path) -> list[dict]:
    """Parse a Santander PDF statement into transaction dicts.

    Santander statements have a clear structure after the "Your transactions" header:
    - Date line: "27th Jan"
    - Description (1-2 lines): "JUST EAT (VIA APPLE PAY), ON 26-01-2026"
    - Amount: "4.88"
    - Balance: "3,565.77"

    We determine income vs spending by tracking balance changes.
    """
    doc = fitz.open(str(pdf_path))
    full_text = ""
    for page in doc:
        full_text += page.get_text() + "\n"
    doc.close()

    # Extract year from the statement header
    year = _extract_statement_year(full_text)
    if not year:
        raise ValueError(f"Could not determine year from statement: {pdf_path}")

    # Extract period to handle year rollover (e.g. Dec→Jan)
    period = _extract_statement_period(full_text)
    start_month = period[0] if period else None

    lines = full_text.split("\n")

    # Find the start of the transactions section
    tx_start = None
    for i, line in enumerate(lines):
        if line.strip().startswith("Your transactions"):
            tx_start = i + 1
            break

    if tx_start is None:
        raise ValueError(f"Could not find 'Your transactions' section in: {pdf_path}")

    # Skip the column headers (Date, Description, Money in, Money out, Balance)
    i = tx_start
    while i < len(lines) and not _DATE_RE.match(lines[i].strip()):
        i += 1

    # Parse transactions: each block is date → description (1+ lines) → amounts
    transactions: list[dict] = []
    prev_balance: float | None = None

    while i < len(lines):
        line = lines[i].strip()

        # Match date line
        date_match = _DATE_RE.match(line)
        if not date_match:
            i += 1
            continue

        day = int(date_match.group(1))
        month_str = date_match.group(2).lower()[:3]

        # Determine year (handle Dec→Jan boundary)
        tx_year = year
        if start_month and period:
            start_m = _MONTHS.get(start_month, 1)
            end_m = _MONTHS.get(period[1], 12)
            cur_m = _MONTHS.get(month_str, 1)
            if start_m > end_m and cur_m >= start_m:
                tx_year = year - 1

        month_num = _MONTHS.get(month_str, 1)
        date_str = f"{tx_year}-{month_num:02d}-{day:02d}"

        i += 1

        # Collect description lines (non-date, non-amount lines)
        description_parts: list[str] = []
        while i < len(lines):
            next_line = lines[i].strip()
            if not next_line or _DATE_RE.match(next_line) or _AMOUNT_RE.match(next_line):
                break
            description_parts.append(next_line)
            i += 1

        description = " ".join(description_parts).strip()

        # Skip non-transaction entries
        if not description or description in _SKIP_DESCRIPTIONS:
            # Still consume any trailing amounts (like the balance figure)
            while i < len(lines) and _AMOUNT_RE.match(lines[i].strip()):
                amount_line = lines[i].strip()
                prev_balance = _parse_amount(amount_line)
                i += 1
            continue

        # Collect amount lines (1 or 2 numbers: amount then balance)
        amounts: list[float] = []
        while i < len(lines) and _AMOUNT_RE.match(lines[i].strip()):
            amounts.append(_parse_amount(lines[i].strip()))
            i += 1

        if len(amounts) < 2:
            # Need at least amount + balance
            logger.warning("Skipping transaction with insufficient amounts: %s", description)
            continue

        tx_amount = amounts[-2]  # second-to-last is the transaction amount
        balance = amounts[-1]  # last is the running balance

        # Determine direction from balance change
        if prev_balance is not None:
            if abs(round(prev_balance + tx_amount, 2) - balance) < 0.02:
                amount = tx_amount  # money in (positive)
            else:
                amount = -tx_amount  # money out (negative)
        else:
            # No previous balance — fall back to keyword detection
            is_income = any(
                kw in description.upper()
                for kw in ["CREDIT FROM", "BILL PAYMENT FROM", "BANK GIRO CREDIT", "REFUND"]
            )
            amount = tx_amount if is_income else -tx_amount

        prev_balance = balance

        tx_id = _deterministic_id(date_str, description, amount, balance)

        transactions.append(
            {
                "tx_id": tx_id,
                "date": date_str,
                "description": description,
                "amount": round(amount, 2),
                "balance": balance,
            }
        )

    return transactions


def import_spending_pdf(
    pdf_path: Path,
    engine,
    source: str = "santander",
) -> ImportResult:
    """Import spending transactions from a bank statement PDF."""
    result = ImportResult(source_file=str(pdf_path))

    try:
        transactions = parse_santander_pdf(pdf_path)
    except Exception as e:
        result.errors.append(f"Failed to parse PDF: {e}")
        return result

    result.total_transactions = len(transactions)

    with Session(engine) as session:
        for tx in transactions:
            row = SpendingTransaction(
                tx_id=tx["tx_id"],
                date=tx["date"],
                description=tx["description"],
                amount=tx["amount"],
                balance=tx["balance"],
                category=None,
                source=source,
            )
            session.merge(row)

            if tx["amount"] > 0:
                result.income_total += tx["amount"]
            else:
                result.spending_total += tx["amount"]

        session.commit()

    result.new_transactions = result.total_transactions
    return result
