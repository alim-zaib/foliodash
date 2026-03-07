"""Pushes DataFrames to Google Sheets tabs via gspread."""

import logging
from datetime import UTC, datetime

import gspread
import pandas as pd
from google.oauth2.service_account import Credentials
from sqlmodel import Session, select

from foliodash.models import (
    AccountSummarySnapshot,
    MonthlyRollup,
    PositionSnapshot,
)

logger = logging.getLogger(__name__)

# Timestamp columns that should be converted to UK-readable format
_TIMESTAMP_COLS = {"fetched_at_utc", "timestamp_utc"}

# Map DB column names → human-readable header names
_HEADER_DISPLAY = {
    "fetched_at_utc": "Date",
    "timestamp_utc": "Date",
    "total_value": "Total Value",
    "investments_value": "Investments Value",
    "cash_free": "Cash (Free)",
    "cash_blocked": "Cash (Blocked)",
    "ppl": "Profit / Loss",
    "currency": "Currency",
    "instrument_code": "Instrument",
    "ticker": "Ticker",
    "name": "Name",
    "quantity": "Quantity",
    "average_price": "Avg Price",
    "current_price": "Current Price",
    "market_value": "Market Value",
    "tx_id": "Transaction ID",
    "type": "Type",
    "amount": "Amount",
    "reference": "Reference",
    "dividend_id": "Dividend ID",
    "withholding_tax": "Withholding Tax",
    "month": "Month",
    "contributions": "Contributions",
    "withdrawals": "Withdrawals",
    "fees": "Fees",
    "dividends": "Dividends",
    "month_end_total_value": "Month End Value",
    "month_end_investments_value": "Month End Investments",
    "month_end_cash": "Month End Cash",
    "net_contribution": "Net Contribution",
    "ppl_pct": "P/L %",
}

# Header formatting: dark navy background, white bold text
_HEADER_FORMAT = {
    "backgroundColor": {"red": 0.1, "green": 0.15, "blue": 0.3},
    "textFormat": {"bold": True, "foregroundColor": {"red": 1, "green": 1, "blue": 1}},
    "horizontalAlignment": "CENTER",
}

# Grey italic formatting for hint text next to yellow input cells
_HINT_FORMAT = {
    "textFormat": {
        "italic": True,
        "foregroundColor": {"red": 0.5, "green": 0.5, "blue": 0.5},
    },
}

SCOPES = [
    "https://www.googleapis.com/auth/spreadsheets",
    "https://www.googleapis.com/auth/drive",
]

# Data tab definitions: (tab_name, model, sort_column, ascending, columns)
# T212 data is now pushed as a single "T212" dashboard tab (see _build_t212_dashboard).
TAB_DEFINITIONS = []

# Old T212_* tabs that should be cleaned up when the new dashboard is pushed
_STALE_T212_TABS = [
    "T212_AccountSummary",
    "T212_Positions",
    "T212_Transactions",
    "T212_Dividends",
    "T212_MonthlyRollup",
]

# Width of the T212 dashboard grid (widest section)
_DASHBOARD_COLS = 6

# Template tabs: created once with headers, never overwritten (use --force to recreate)
TEMPLATE_TABS = {
    "Budget": [],  # Special — seeded with tax calculator, budget, and monthly spending
    "Overview": [],  # Special — seeded with net worth overview
}

# Yellow-input cell ranges that hold user-entered data (preserved during --force)
_BUDGET_USER_CELLS = [
    "B1",  # salary
    "B14:B18",  # budget amounts before Subscriptions
    "B20:B23",  # budget amounts after Subscriptions (B19 is =G24 formula)
    "F14:F23",  # subscription service names
    "G14:G23",  # subscription costs
    "B28",
    "B29",  # pension value + date
    "B32",
    "B33",  # student loan balance + date
    "B37",  # student loan manual override
]
_OVERVIEW_USER_CELLS = [
    "B6",  # cash/savings
    "B7",  # other assets
]
_TAB_USER_CELLS: dict[str, list[str]] = {
    "Budget": _BUDGET_USER_CELLS,
    "Overview": _OVERVIEW_USER_CELLS,
}

# ── UK 2025/26 Tax Formulas for Google Sheets ──────────────────────────
# All formulas reference B1 (annual gross salary).
# Income Tax: Personal Allowance 12,570 / Basic 20% to 50,270 / Higher 40% to 125,140
_TAX_FORMULA = (
    '=IF(B1="", 0,'
    " MAX(0, MIN(B1, 50270) - 12570) * 0.2"
    " + MAX(0, MIN(B1, 125140) - 50270) * 0.4"
    " + MAX(0, B1 - 125140) * 0.45)"
)
# Employee NI: 8% on 12,570-50,270, 2% above 50,270
_NI_FORMULA = '=IF(B1="", 0, MAX(0, MIN(B1, 50270) - 12570) * 0.08 + MAX(0, B1 - 50270) * 0.02)'
# Student Loan Plan 2: 9% on earnings above 28,470
_SL_FORMULA = '=IF(B1="", 0, MAX(0, B1 - 28470) * 0.09)'

_BUDGET_CATEGORIES = [
    "Rent",
    "Bills & Utilities",
    "Groceries",
    "Transport",
    "Eating Out",
    "Subscriptions",
    "Shopping",
    "Savings & Investments",
    "Fun & Entertainment",
    "Other",
]

# Full seed data for the combined Budget tab (row-by-row, columns A-D)
# Sections: Tax Calculator (rows 1-10), Budget (rows 12-25)
# Subscription tracker side-table (columns F-G, rows 12-24, next to MONTHLY BUDGET)
SUBSCRIPTION_SEED: list[list[str]] = [
    # Row 12: section header
    ["SUBSCRIPTIONS", ""],
    # Row 13: column headers
    ["Service", "Monthly Cost"],
    # Rows 14-23: 10 empty input rows
    *[["", ""] for _ in range(10)],
    # Row 24: total
    ["Total", "=SUM(G14:G23)"],
]

BUDGET_SEED: list[list[str]] = [
    # Row 1: salary input
    ["Annual Gross Salary", "", "<-- Enter annual salary e.g. 35000", ""],
    # Row 2: blank
    ["", "", "", ""],
    # Row 3: deductions header
    ["DEDUCTIONS", "Annual", "Monthly", ""],
    # Row 4-6: tax / NI / student loan
    ["Income Tax", _TAX_FORMULA, "=B4/12", ""],
    ["National Insurance", _NI_FORMULA, "=B5/12", ""],
    ["Student Loan (Plan 2)", _SL_FORMULA, "=B6/12", ""],
    # Row 7: total deductions
    ["Total Deductions", "=SUM(B4:B6)", "=B7/12", ""],
    # Row 8: blank
    ["", "", "", ""],
    # Row 9-10: take-home
    ["Annual Take-Home", '=IF(B1="", 0, B1-B7)', "", ""],
    ["Monthly Take-Home", '=IF(B1="", 0, B9/12)', "", ""],
    # Row 11: blank
    ["", "", "", ""],
    # Row 12: budget section title
    ["MONTHLY BUDGET", "", "", ""],
    # Row 13: budget headers
    ["Category", "Budget", "% of Take-Home", "Notes"],
    # Rows 14-23: categories (formulas for % column)
    *[
        [cat, "=G24" if cat == "Subscriptions" else "", f"=IF(B10=0, 0, B{14 + i}/B10*100)", ""]
        for i, cat in enumerate(_BUDGET_CATEGORIES)
    ],
    # Row 24: total budgeted
    ["Total Budgeted", "=SUM(B14:B23)", "=IF(B10=0, 0, B24/B10*100)", ""],
    # Row 25: remaining
    ["Remaining", "=B10-B24", "=IF(B10=0, 0, B25/B10*100)", ""],
    # Row 26: blank
    ["", "", "", ""],
    # Row 27: pension section title
    ["PENSION TRACKER", "", "", ""],
    # Row 28: pension value (yellow input)
    ["Pension Value", "", "<-- Enter current pension value", ""],
    # Row 29: last updated (yellow input)
    ["Last Updated", "", "<-- Date last checked e.g. 2026-03", ""],
    # Row 30: blank
    ["", "", "", ""],
    # Row 31: student loan section title
    ["STUDENT LOAN TRACKER", "", "", ""],
    # Row 32: last known balance (yellow input — enter from SLC)
    ["Last Known Balance", "", "<-- From SLC website", ""],
    # Row 33: date checked (yellow input)
    ["Date Checked (YYYY-MM)", "", "<-- e.g. 2026-03", ""],
    # Row 34: monthly repayment (from deductions)
    ["Monthly Repayment", "=C6", "", ""],
    # Row 35: months since check (auto-calculated)
    [
        "Months Since Check",
        '=IF(B33="", 0, IFERROR((YEAR(TODAY())-LEFT(B33,4))*12 + MONTH(TODAY())-RIGHT(B33,2), 0))',
        "",
        "",
    ],
    # Row 36: auto estimate (projects forward from last known)
    ["Auto Estimate", '=IF(B32="", 0, B32-(B34*B35))', "", ""],
    # Row 37: manual override (yellow input — optional, takes priority)
    ["Manual Override", "", "<-- Optional: enter exact balance", ""],
    # Row 38: current balance (picks manual if filled, else auto)
    ["Current Balance", '=IF(B37="", B36, B37)', "", ""],
]


# Full seed data for the Overview tab (net worth tracker)
OVERVIEW_SEED: list[list[str]] = [
    # Row 1: section header
    ["NET WORTH OVERVIEW", "", ""],
    # Row 2: blank
    ["", "", ""],
    # Row 3: asset column headers
    ["Asset", "Value", "Notes"],
    # Row 4: investments from T212 dashboard
    ["Investments (T212)", "=T212!A3", ""],
    # Row 5: pension value (manual from Budget)
    ["Pension", "=Budget!B28", "<-- Enter in Budget tab"],
    # Row 6: cash / savings (yellow input)
    ["Cash / Savings", "", "<-- Total across all accounts"],
    # Row 7: other assets (yellow input)
    ["Other Assets", "", "<-- e.g. car, property"],
    # Row 8: blank
    ["", "", ""],
    # Row 9: total assets
    ["Total Assets", "=SUM(B4:B7)", ""],
    # Row 10: blank
    ["", "", ""],
    # Row 11: liabilities section header
    ["LIABILITIES", "", ""],
    # Row 12: liability column headers
    ["Liability", "Value", "Notes"],
    # Row 13: student loan
    ["Student Loan", "=Budget!B38", ""],
    # Row 14: blank
    ["", "", ""],
    # Row 15: total liabilities
    ["Total Liabilities", "=B13", ""],
    # Row 16: blank
    ["", "", ""],
    # Row 17: net worth (after liabilities)
    ["NET WORTH", "=B9-B15", ""],
    # Row 18: net worth excluding liabilities (assets only)
    ["Net Worth (excl. Liabilities)", "=B9", ""],
    # Row 19: blank
    ["", "", ""],
    # Row 20: last updated
    ["Last Updated", "=TODAY()", ""],
]


def _format_timestamp(utc_str: str, tz: str = "Europe/London") -> str:
    """Convert UTC ISO 8601 timestamp to readable UK format: '04 Mar 2026 18:39'."""
    if not utc_str or not isinstance(utc_str, str):
        return str(utc_str)
    try:
        ts = pd.Timestamp(utc_str)
        if ts.tzinfo is None:
            ts = ts.tz_localize("UTC")
        return ts.tz_convert(tz).strftime("%d %b %Y %H:%M")
    except Exception:
        return str(utc_str)


def _format_header_row(ws: gspread.Worksheet, num_cols: int, num_rows: int) -> None:
    """Apply bold white-on-navy formatting, freeze header, and add filter to data range."""
    if num_cols < 1:
        return
    last_col = chr(ord("A") + min(num_cols - 1, 25))
    ws.format(f"A1:{last_col}1", _HEADER_FORMAT)
    ws.freeze(rows=1)

    # Add basic filter (auto-filter dropdowns) across the data range
    if num_rows > 0:
        ws.set_basic_filter(f"A1:{last_col}{num_rows + 1}")  # +1 for header row

    # Alternating row colours for readability
    if num_rows > 1:
        alt_format = {"backgroundColor": {"red": 0.93, "green": 0.95, "blue": 0.98}}
        for row_idx in range(3, num_rows + 2, 2):  # every other data row (1-indexed, skip header)
            ws.format(f"A{row_idx}:{last_col}{row_idx}", alt_format)

    # Auto-resize all columns to fit content
    ws.spreadsheet.batch_update(
        {
            "requests": [
                {
                    "autoResizeDimensions": {
                        "dimensions": {
                            "sheetId": ws.id,
                            "dimension": "COLUMNS",
                            "startIndex": 0,
                            "endIndex": num_cols,
                        }
                    }
                }
            ]
        }
    )


def _format_budget_tab(ws: gspread.Worksheet) -> None:
    """Apply formatting to the combined Budget tab."""
    yellow_bg = {
        "backgroundColor": {"red": 1, "green": 0.95, "blue": 0.6},
        "textFormat": {"bold": True},
    }
    section_header = {
        "backgroundColor": {"red": 0.1, "green": 0.15, "blue": 0.3},
        "textFormat": {"bold": True, "foregroundColor": {"red": 1, "green": 1, "blue": 1}},
    }
    bold = {"textFormat": {"bold": True}}

    # B1: yellow highlight for salary input
    ws.format("B1", yellow_bg)
    # A1 label bold
    ws.format("A1", bold)
    # Row 3: DEDUCTIONS header
    ws.format("A3:C3", section_header)
    # Row 7: Total Deductions bold
    ws.format("A7:C7", bold)
    # Row 9-10: Take-home bold
    ws.format("A9:B10", bold)
    # Row 12: MONTHLY BUDGET title
    ws.format("A12:D12", section_header)
    # Row 13: Budget column headers
    ws.format("A13:D13", section_header)
    # Row 24-25: Total Budgeted / Remaining bold
    ws.format("A24:D25", bold)
    # Row 27: PENSION TRACKER title
    ws.format("A27:D27", section_header)
    # B28: yellow input (pension value)
    ws.format("B28", yellow_bg)
    # B29: yellow input (last updated)
    ws.format("B29", yellow_bg)
    # Row 31: STUDENT LOAN TRACKER title
    ws.format("A31:D31", section_header)
    # B32: yellow input (last known balance)
    ws.format("B32", yellow_bg)
    # B33: yellow input (date checked)
    ws.format("B33", yellow_bg)
    # B37: yellow input (manual override)
    ws.format("B37", yellow_bg)
    # Row 38: Current Balance bold
    ws.format("A38:B38", bold)

    # Hint text: grey italic for input guidance
    ws.format("C1", _HINT_FORMAT)
    ws.format("C28:C29", _HINT_FORMAT)
    ws.format("C32:C33", _HINT_FORMAT)
    ws.format("C37", _HINT_FORMAT)

    # ── Subscription tracker (F-G) ────────────────────────────────────
    # F12:G12 — section header
    ws.format("F12:G12", section_header)
    # F13:G13 — column headers
    ws.format("F13:G13", section_header)
    # G14:G23 — yellow input cells for monthly cost
    ws.format("G14:G23", yellow_bg)
    # F24:G24 — total row bold
    ws.format("F24:G24", bold)

    # Auto-resize columns A-G
    ws.spreadsheet.batch_update(
        {
            "requests": [
                {
                    "autoResizeDimensions": {
                        "dimensions": {
                            "sheetId": ws.id,
                            "dimension": "COLUMNS",
                            "startIndex": 0,
                            "endIndex": 7,
                        }
                    }
                }
            ]
        }
    )


def _format_overview_tab(ws: gspread.Worksheet) -> None:
    """Apply formatting to the Overview tab."""
    yellow_bg = {
        "backgroundColor": {"red": 1, "green": 0.95, "blue": 0.6},
        "textFormat": {"bold": True},
    }
    section_header = {
        "backgroundColor": {"red": 0.1, "green": 0.15, "blue": 0.3},
        "textFormat": {"bold": True, "foregroundColor": {"red": 1, "green": 1, "blue": 1}},
    }
    bold = {"textFormat": {"bold": True}}

    # Row 1: NET WORTH OVERVIEW header
    ws.format("A1:C1", section_header)
    # Row 3: Asset column headers
    ws.format("A3:C3", section_header)
    # B5: yellow bg (pension — manual input via Budget tab)
    ws.format("B5", yellow_bg)
    # C5: hint text for pension
    ws.format("C5", _HINT_FORMAT)
    # B6, B7: yellow inputs (Cash / Savings, Other Assets)
    ws.format("B6", yellow_bg)
    ws.format("B7", yellow_bg)
    # Row 9: Total Assets bold
    ws.format("A9:C9", bold)
    # Row 11: LIABILITIES header
    ws.format("A11:C11", section_header)
    # Row 12: Liability column headers
    ws.format("A12:C12", section_header)
    # Hint text: grey italic for input guidance
    ws.format("C6", _HINT_FORMAT)
    ws.format("C7", _HINT_FORMAT)

    # Row 15: Total Liabilities bold
    ws.format("A15:C15", bold)
    # Row 17: NET WORTH bold
    ws.format("A17:C17", bold)
    # Row 18: Net Worth (excl. Liabilities) bold
    ws.format("A18:C18", bold)

    # Auto-resize columns
    ws.spreadsheet.batch_update(
        {
            "requests": [
                {
                    "autoResizeDimensions": {
                        "dimensions": {
                            "sheetId": ws.id,
                            "dimension": "COLUMNS",
                            "startIndex": 0,
                            "endIndex": 3,
                        }
                    }
                }
            ]
        }
    )


def _build_t212_dashboard(session: Session) -> tuple[list[list], list[int]]:
    """Build the combined T212 dashboard grid.

    Returns (grid_rows, header_row_indices) where header_row_indices are
    0-based row indices that should receive navy/white section formatting.
    """
    grid: list[list] = []
    header_rows: list[int] = []

    def pad(row: list) -> list:
        return row + [""] * (_DASHBOARD_COLS - len(row))

    def add_section(title: str) -> None:
        header_rows.append(len(grid))
        grid.append(pad([title]))

    def add_col_headers(headers: list[str]) -> None:
        header_rows.append(len(grid))
        grid.append(pad(headers))

    def add_blank() -> None:
        grid.append(pad([]))

    # ── PORTFOLIO OVERVIEW ──────────────────────────────────────────────
    add_section("PORTFOLIO OVERVIEW")
    add_col_headers(["Total Value", "Investments", "Cash", "P&L", "Currency", "Last Updated"])

    snap = session.exec(
        select(AccountSummarySnapshot).order_by(
            AccountSummarySnapshot.fetched_at_utc.desc()  # type: ignore[union-attr]
        )
    ).first()
    if snap:
        grid.append(
            pad(
                [
                    snap.total_value or "",
                    snap.investments_value or "",
                    snap.cash_free or "",
                    snap.ppl or "",
                    snap.currency or "",
                    _format_timestamp(snap.fetched_at_utc),
                ]
            )
        )

    add_blank()

    # ── CURRENT HOLDINGS ────────────────────────────────────────────────
    add_section("CURRENT HOLDINGS")
    add_col_headers(["Ticker", "Qty", "Avg Price", "Current Price", "Market Value", "P&L %"])

    positions = session.exec(select(PositionSnapshot)).all()
    if positions:
        latest_fetch = max(p.fetched_at_utc for p in positions)
        positions = [p for p in positions if p.fetched_at_utc == latest_fetch]
        positions.sort(key=lambda p: p.market_value or 0, reverse=True)
        for p in positions:
            ppl_pct = ""
            if p.average_price and p.current_price and p.average_price != 0:
                ppl_pct = round((p.current_price - p.average_price) / p.average_price * 100, 2)
            grid.append(
                pad(
                    [
                        p.ticker or "",
                        p.quantity,
                        p.average_price or "",
                        p.current_price or "",
                        p.market_value or "",
                        ppl_pct,
                    ]
                )
            )

    add_blank()

    # ── MONTHLY SUMMARY ─────────────────────────────────────────────────
    # Column order matters — Budget formulas reference T212!B:B (Contributions),
    # T212!C:C (Dividends), T212!D:D (Month End Value) via MATCH on month in A.
    add_section("MONTHLY SUMMARY")
    add_col_headers(["Month", "Contributions", "Dividends", "Month End Value", "Net Contribution"])

    rollups = session.exec(select(MonthlyRollup)).all()
    rollups.sort(key=lambda r: r.month, reverse=True)
    for r in rollups:
        grid.append(
            pad(
                [
                    r.month,
                    r.contributions,
                    r.dividends,
                    r.month_end_total_value or "",
                    r.net_contribution,
                ]
            )
        )

    return grid, header_rows


def _format_t212_dashboard(ws: gspread.Worksheet, header_rows: list[int]) -> None:
    """Apply navy/white formatting to section headers and auto-resize columns."""
    last_col = chr(ord("A") + _DASHBOARD_COLS - 1)

    for row_idx in header_rows:
        row_num = row_idx + 1  # sheets are 1-indexed
        ws.format(f"A{row_num}:{last_col}{row_num}", _HEADER_FORMAT)

    ws.spreadsheet.batch_update(
        {
            "requests": [
                {
                    "autoResizeDimensions": {
                        "dimensions": {
                            "sheetId": ws.id,
                            "dimension": "COLUMNS",
                            "startIndex": 0,
                            "endIndex": _DASHBOARD_COLS,
                        }
                    }
                }
            ]
        }
    )


def _get_gspread_client(service_account_json_path: str) -> gspread.Client:
    """Authenticate with Google using service account credentials."""
    creds = Credentials.from_service_account_file(service_account_json_path, scopes=SCOPES)
    return gspread.authorize(creds)


def _get_or_create_worksheet(
    spreadsheet: gspread.Spreadsheet, tab_name: str, rows: int = 1000, cols: int = 20
) -> gspread.Worksheet:
    """Get an existing worksheet or create a new one."""
    try:
        return spreadsheet.worksheet(tab_name)
    except gspread.WorksheetNotFound:
        return spreadsheet.add_worksheet(title=tab_name, rows=rows, cols=cols)


def _check_stale_data(engine) -> bool:
    """Return True if the last sync is more than 24 hours old."""
    with Session(engine) as session:
        snaps = session.exec(
            select(AccountSummarySnapshot).order_by(
                AccountSummarySnapshot.fetched_at_utc.desc()  # type: ignore[union-attr]
            )
        ).first()
        if not snaps:
            return True
        last_fetch = datetime.fromisoformat(snaps.fetched_at_utc.replace("Z", "+00:00"))
        age = datetime.now(UTC) - last_fetch
        return age.total_seconds() > 86400


def _save_user_inputs(ws: gspread.Worksheet, ranges: list[str]) -> dict[str, list[list]]:
    """Read user-entered cell values so they can be restored after a tab recreate."""
    saved: dict[str, list[list]] = {}
    for cell_range in ranges:
        try:
            values = ws.get(cell_range)
            if values:
                saved[cell_range] = values
        except Exception:
            pass
    return saved


def _restore_user_inputs(ws: gspread.Worksheet, saved: dict[str, list[list]]) -> None:
    """Write back previously saved user inputs."""
    for cell_range, values in saved.items():
        if values:
            try:
                ws.update(values, cell_range, raw=False)
            except Exception as e:
                logger.warning("Could not restore %s: %s", cell_range, e)


def push_to_sheets(
    engine,
    sheet_id: str,
    service_account_json: str,
    dry_run: bool = False,
    scope: str = "all",
    force: bool = False,
) -> list[str]:
    """Push tabs to Google Sheets. Returns list of errors.

    scope: "all" (default), "data" (T212_* + Spending), or "personal" (Budget).
    force: if True, delete and recreate personal template tabs.
    """
    errors: list[str] = []
    push_data = scope in ("all", "data")
    push_personal = scope in ("all", "personal")

    if push_data and _check_stale_data(engine):
        logger.warning("Last sync is >24h old or no data exists. Consider running sync first.")

    gc = _get_gspread_client(service_account_json)
    spreadsheet = gc.open_by_key(sheet_id)

    # Push data tabs (overwrite each time)
    if push_data:
        with Session(engine) as session:
            # ── T212 combined dashboard ─────────────────────────────────
            try:
                grid, header_rows = _build_t212_dashboard(session)

                if dry_run:
                    logger.info("[DRY RUN] Would write %d rows to T212", len(grid))
                else:
                    ws = _get_or_create_worksheet(spreadsheet, "T212")
                    ws.clear()
                    ws.spreadsheet.batch_update(
                        {
                            "requests": [
                                {
                                    "repeatCell": {
                                        "range": {"sheetId": ws.id},
                                        "fields": "userEnteredFormat",
                                    }
                                },
                                {
                                    "clearBasicFilter": {"sheetId": ws.id},
                                },
                            ]
                        }
                    )
                    ws.update(grid, "A1")
                    _format_t212_dashboard(ws, header_rows)
                    logger.info("Wrote %d rows to T212", len(grid))
            except Exception as e:
                logger.error("Failed to write T212 dashboard: %s", e)
                errors.append(f"T212: {e}")

            # ── Delete old T212_* tabs ──────────────────────────────────
            if not dry_run:
                for stale_tab in _STALE_T212_TABS:
                    try:
                        old_ws = spreadsheet.worksheet(stale_tab)
                        spreadsheet.del_worksheet(old_ws)
                        logger.info("Deleted stale tab %s", stale_tab)
                    except gspread.WorksheetNotFound:
                        pass
                    except Exception as e:
                        logger.warning("Could not delete stale tab %s: %s", stale_tab, e)

            # ── Spending_Transactions (and any other data tabs) ─────────
            for tab_name, model, sort_col, ascending, columns in TAB_DEFINITIONS:
                try:
                    rows = session.exec(select(model)).all()

                    records = []
                    for row in rows:
                        d = row.model_dump()
                        record = {}
                        for col in columns:
                            val = d.get(col)
                            if col in _TIMESTAMP_COLS and isinstance(val, str):
                                val = _format_timestamp(val)
                            record[col] = val
                        records.append(record)

                    df = pd.DataFrame(records, columns=columns)
                    if not df.empty and sort_col in df.columns:
                        df = df.sort_values(sort_col, ascending=ascending)

                    if dry_run:
                        logger.info("[DRY RUN] Would write %d rows to %s", len(df), tab_name)
                        continue

                    ws = _get_or_create_worksheet(spreadsheet, tab_name)
                    ws.clear()
                    ws.spreadsheet.batch_update(
                        {
                            "requests": [
                                {
                                    "repeatCell": {
                                        "range": {"sheetId": ws.id},
                                        "fields": "userEnteredFormat",
                                    }
                                },
                                {
                                    "clearBasicFilter": {"sheetId": ws.id},
                                },
                            ]
                        }
                    )

                    display_headers = [_HEADER_DISPLAY.get(c, c) for c in columns]
                    data = [display_headers, *df.fillna("").values.tolist()]
                    ws.update(data, "A1")
                    _format_header_row(ws, len(columns), len(df))

                    logger.info("Wrote %d rows to %s", len(df), tab_name)

                except Exception as e:
                    logger.error("Failed to write tab %s: %s", tab_name, e)
                    errors.append(f"{tab_name}: {e}")

    # Create template tabs (headers only, never overwrite)
    if not push_personal:
        return errors

    # Auto-delete stale Monthly_Summary tab (merged into Budget)
    if not dry_run:
        try:
            old_ms = spreadsheet.worksheet("Monthly_Summary")
            spreadsheet.del_worksheet(old_ms)
            logger.info("Deleted stale Monthly_Summary tab")
        except gspread.WorksheetNotFound:
            pass
        except Exception as e:
            logger.warning("Could not delete Monthly_Summary tab: %s", e)

    for tab_name, headers in TEMPLATE_TABS.items():
        try:
            saved_inputs: dict[str, list[list]] = {}
            try:
                existing = spreadsheet.worksheet(tab_name)
                if force:
                    # Save user-entered data before deleting
                    user_cells = _TAB_USER_CELLS.get(tab_name, [])
                    if user_cells:
                        saved_inputs = _save_user_inputs(existing, user_cells)
                        logger.info(
                            "Saved %d user input ranges from %s", len(saved_inputs), tab_name
                        )
                    spreadsheet.del_worksheet(existing)
                    logger.info("Deleted existing tab %s (--force)", tab_name)
                else:
                    # Tab exists — don't touch it
                    continue
            except gspread.WorksheetNotFound:
                pass

            if dry_run:
                logger.info("[DRY RUN] Would create template tab %s", tab_name)
                continue

            ws = spreadsheet.add_worksheet(title=tab_name, rows=1000, cols=20)

            if tab_name == "Budget":
                ws.update(BUDGET_SEED, "A1", raw=False)
                ws.update(SUBSCRIPTION_SEED, "F12", raw=False)
                _format_budget_tab(ws)
            elif tab_name == "Overview":
                ws.update(OVERVIEW_SEED, "A1", raw=False)
                _format_overview_tab(ws)
            elif headers:
                ws.update([headers], "A1")

            # Restore user-entered data if we saved any
            if saved_inputs:
                _restore_user_inputs(ws, saved_inputs)
                logger.info("Restored user inputs to %s", tab_name)

            logger.info("Created template tab %s", tab_name)

        except Exception as e:
            logger.error("Failed to create template tab %s: %s", tab_name, e)
            errors.append(f"{tab_name}: {e}")

    return errors
