"""Pagination loop correctness tests."""

import json
from pathlib import Path
from unittest.mock import MagicMock

import httpx

from foliodash.t212_api import _paginate, fetch_dividends, fetch_transactions

FIXTURES_DIR = Path(__file__).parent / "fixtures"


def _load_fixture(name: str):
    with open(FIXTURES_DIR / name) as f:
        return json.load(f)


def _mock_response(data: dict | list, status_code: int = 200) -> httpx.Response:
    """Create a mock httpx.Response."""
    return httpx.Response(
        status_code=status_code,
        json=data,
        request=httpx.Request("GET", "https://test.com"),
    )


class TestPagination:
    """Test the pagination helper collects all items across pages."""

    def test_single_page(self):
        """Single page with no nextPagePath returns all items."""
        page = {"items": [{"id": 1}, {"id": 2}], "nextPagePath": None}

        client = MagicMock()
        client.request.return_value = _mock_response(page)

        result = _paginate(client, "/test")
        assert len(result) == 2
        assert result[0]["id"] == 1
        assert result[1]["id"] == 2
        assert client.request.call_count == 1

    def test_multi_page(self):
        """Multiple pages are followed until nextPagePath is null."""
        page1 = _load_fixture("transactions_page1.json")
        page2 = _load_fixture("transactions_page2.json")

        client = MagicMock()
        client.request.side_effect = [
            _mock_response(page1),
            _mock_response(page2),
        ]

        result = _paginate(client, "/history/transactions")
        assert len(result) == 4
        assert result[0]["id"] == "tx-001"
        assert result[3]["id"] == "tx-004"
        assert client.request.call_count == 2

    def test_empty_page(self):
        """Empty items list with no nextPagePath returns empty list."""
        page = {"items": [], "nextPagePath": None}

        client = MagicMock()
        client.request.return_value = _mock_response(page)

        result = _paginate(client, "/test")
        assert result == []

    def test_three_pages(self):
        """Three pages of results are concatenated correctly."""
        pages = [
            {"items": [{"id": "a"}], "nextPagePath": "/page2"},
            {"items": [{"id": "b"}, {"id": "c"}], "nextPagePath": "/page3"},
            {"items": [{"id": "d"}], "nextPagePath": None},
        ]

        client = MagicMock()
        client.request.side_effect = [_mock_response(p) for p in pages]

        result = _paginate(client, "/page1")
        assert len(result) == 4
        ids = [item["id"] for item in result]
        assert ids == ["a", "b", "c", "d"]
        assert client.request.call_count == 3


class TestFetchFunctions:
    """Test the fetch_transactions and fetch_dividends wrappers."""

    def test_fetch_transactions_paginated(self):
        """fetch_transactions follows pagination and returns all items."""
        page1 = _load_fixture("transactions_page1.json")
        page2 = _load_fixture("transactions_page2.json")

        client = MagicMock()
        client.request.side_effect = [
            _mock_response(page1),
            _mock_response(page2),
        ]

        result = fetch_transactions(client)
        assert len(result) == 4

    def test_fetch_dividends(self):
        """fetch_dividends returns all dividend items."""
        divs = _load_fixture("dividends.json")

        client = MagicMock()
        client.request.return_value = _mock_response(divs)

        result = fetch_dividends(client)
        assert len(result) == 2
        assert result[0]["ticker"] == "AAPL_US_EQ"
