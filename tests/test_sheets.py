"""Mock gspread tests — verify headers, data written, and tab creation."""

from unittest.mock import MagicMock, patch

from sqlmodel import Session

from foliodash.models import (
    AccountSummarySnapshot,
    MonthlyRollup,
    PositionSnapshot,
)
from foliodash.services.sheets_service import (
    TEMPLATE_TABS,
    push_to_sheets,
)


def _seed_sheets_data(session: Session) -> None:
    """Seed minimal data for sheets push testing."""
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
    session.add(
        PositionSnapshot(
            fetched_at_utc="2025-01-31T18:00:00Z",
            instrument_code="AAPL_US_EQ",
            ticker="AAPL_US_EQ",
            name="Apple Inc",
            quantity=10.5,
            average_price=150.00,
            current_price=175.50,
            market_value=1842.75,
            ppl=267.75,
            currency="USD",
            raw_json="{}",
        )
    )
    session.add(
        MonthlyRollup(
            month="2025-01",
            contributions=700.00,
            withdrawals=0.00,
            fees=0.00,
            dividends=5.25,
            month_end_total_value=5500.00,
            month_end_investments_value=4000.00,
            month_end_cash=1500.00,
            net_contribution=700.00,
        )
    )
    session.commit()


class TestSheetsPush:
    """Test the Google Sheets push service with mocked gspread."""

    @patch("foliodash.services.sheets_service._get_gspread_client")
    def test_push_writes_all_tabs(self, mock_get_client, in_memory_engine):
        """T212 dashboard + Spending_Transactions + Budget tabs are created."""
        with Session(in_memory_engine) as session:
            _seed_sheets_data(session)

        mock_spreadsheet = MagicMock()
        mock_client = MagicMock()
        mock_client.open_by_key.return_value = mock_spreadsheet
        mock_get_client.return_value = mock_client

        mock_worksheets = {}

        def mock_worksheet(name):
            if name in mock_worksheets:
                return mock_worksheets[name]
            import gspread

            raise gspread.WorksheetNotFound(name)

        def mock_add_worksheet(title, rows, cols):
            ws = MagicMock()
            mock_worksheets[title] = ws
            return ws

        mock_spreadsheet.worksheet.side_effect = mock_worksheet
        mock_spreadsheet.add_worksheet.side_effect = mock_add_worksheet

        errors = push_to_sheets(
            engine=in_memory_engine,
            sheet_id="test-sheet-id",
            service_account_json="fake-path.json",
        )

        assert errors == []
        # 1 T212 dashboard + 1 Budget + 1 Overview = 3 tabs
        assert mock_spreadsheet.add_worksheet.call_count == 3

    @patch("foliodash.services.sheets_service._get_gspread_client")
    def test_t212_dashboard_structure(self, mock_get_client, in_memory_engine):
        """Verify the T212 dashboard contains all expected sections."""
        with Session(in_memory_engine) as session:
            _seed_sheets_data(session)

        mock_spreadsheet = MagicMock()
        mock_client = MagicMock()
        mock_client.open_by_key.return_value = mock_spreadsheet
        mock_get_client.return_value = mock_client

        mock_ws = MagicMock()

        def mock_worksheet(name):
            import gspread

            raise gspread.WorksheetNotFound(name)

        mock_spreadsheet.worksheet.side_effect = mock_worksheet
        mock_spreadsheet.add_worksheet.return_value = mock_ws

        push_to_sheets(
            engine=in_memory_engine,
            sheet_id="test-sheet-id",
            service_account_json="fake-path.json",
            scope="data",
        )

        # T212 dashboard is the first update call
        t212_data = mock_ws.update.call_args_list[0][0][0]

        # Extract section titles (first column of rows that are section headers)
        section_titles = [
            row[0]
            for row in t212_data
            if isinstance(row[0], str) and row[0].isupper() and len(row[0]) > 3
        ]
        assert "PORTFOLIO OVERVIEW" in section_titles
        assert "CURRENT HOLDINGS" in section_titles
        assert "MONTHLY SUMMARY" in section_titles

        # Verify portfolio data row exists (after overview header + column headers)
        assert t212_data[2][0] == 5500.00  # total_value

        # Verify monthly summary row has correct column order for Budget formula refs
        # Find the MONTHLY SUMMARY section
        for i, row in enumerate(t212_data):
            if row[0] == "MONTHLY SUMMARY":
                col_headers = t212_data[i + 1]
                assert col_headers[0] == "Month"
                assert col_headers[1] == "Contributions"
                assert col_headers[2] == "Dividends"
                assert col_headers[3] == "Month End Value"
                # Data row
                data_row = t212_data[i + 2]
                assert data_row[0] == "2025-01"
                assert data_row[1] == 700.00
                break

    @patch("foliodash.services.sheets_service._get_gspread_client")
    def test_template_tabs_not_overwritten(self, mock_get_client, in_memory_engine):
        """Existing template tabs are not overwritten."""
        with Session(in_memory_engine) as session:
            _seed_sheets_data(session)

        mock_spreadsheet = MagicMock()
        mock_client = MagicMock()
        mock_client.open_by_key.return_value = mock_spreadsheet
        mock_get_client.return_value = mock_client

        existing_template_ws = MagicMock()

        def mock_worksheet(name):
            if name in TEMPLATE_TABS:
                return existing_template_ws
            import gspread

            raise gspread.WorksheetNotFound(name)

        mock_spreadsheet.worksheet.side_effect = mock_worksheet
        mock_spreadsheet.add_worksheet.return_value = MagicMock()

        push_to_sheets(
            engine=in_memory_engine,
            sheet_id="test-sheet-id",
            service_account_json="fake-path.json",
        )

        # Template tabs should NOT have been written to
        existing_template_ws.update.assert_not_called()
        existing_template_ws.clear.assert_not_called()

    @patch("foliodash.services.sheets_service._get_gspread_client")
    def test_dry_run(self, mock_get_client, in_memory_engine):
        """Dry run doesn't write any data."""
        with Session(in_memory_engine) as session:
            _seed_sheets_data(session)

        mock_spreadsheet = MagicMock()
        mock_client = MagicMock()
        mock_client.open_by_key.return_value = mock_spreadsheet
        mock_get_client.return_value = mock_client

        errors = push_to_sheets(
            engine=in_memory_engine,
            sheet_id="test-sheet-id",
            service_account_json="fake-path.json",
            dry_run=True,
        )

        assert errors == []
        mock_spreadsheet.add_worksheet.assert_not_called()

    @patch("foliodash.services.sheets_service._get_gspread_client")
    def test_stale_monthly_summary_deleted(self, mock_get_client, in_memory_engine):
        """Monthly_Summary tab is auto-deleted when pushing personal tabs."""
        with Session(in_memory_engine) as session:
            _seed_sheets_data(session)

        mock_spreadsheet = MagicMock()
        mock_client = MagicMock()
        mock_client.open_by_key.return_value = mock_spreadsheet
        mock_get_client.return_value = mock_client

        monthly_summary_ws = MagicMock()
        mock_worksheets = {"Monthly_Summary": monthly_summary_ws}

        def mock_worksheet(name):
            if name in mock_worksheets:
                return mock_worksheets[name]
            import gspread

            raise gspread.WorksheetNotFound(name)

        mock_spreadsheet.worksheet.side_effect = mock_worksheet
        mock_spreadsheet.add_worksheet.return_value = MagicMock()

        push_to_sheets(
            engine=in_memory_engine,
            sheet_id="test-sheet-id",
            service_account_json="fake-path.json",
            scope="personal",
        )

        mock_spreadsheet.del_worksheet.assert_any_call(monthly_summary_ws)
