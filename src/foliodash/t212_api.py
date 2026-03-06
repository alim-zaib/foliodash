"""Methods for each T212 API endpoint, with pagination support."""

import logging

import httpx

from foliodash.http_client import T212HttpError, request_with_retry

logger = logging.getLogger(__name__)


def _paginate(client: httpx.Client, path: str) -> list[dict]:
    """Follow nextPagePath pagination until exhausted. Returns all items."""
    all_items: list[dict] = []
    current_path = path

    while current_path:
        response = request_with_retry(client, "GET", current_path)
        data = response.json()
        items = data.get("items", [])
        all_items.extend(items)

        current_path = data.get("nextPagePath") or ""

    return all_items


def fetch_account_cash(client: httpx.Client) -> dict | None:
    """Fetch account cash balances (non-paginated)."""
    try:
        response = request_with_retry(client, "GET", "/equity/account/cash")
        return response.json()
    except T212HttpError as e:
        if e.status_code == 404:
            return None
        logger.error("Failed to fetch account cash: %s", e)
        raise


def fetch_positions(client: httpx.Client) -> list[dict] | None:
    """Fetch current positions/holdings (non-paginated, returns a list)."""
    try:
        response = request_with_retry(client, "GET", "/equity/portfolio")
        return response.json()
    except T212HttpError as e:
        if e.status_code == 404:
            return None
        logger.error("Failed to fetch positions: %s", e)
        raise


def fetch_transactions(client: httpx.Client) -> list[dict]:
    """Fetch all cash transactions (paginated)."""
    try:
        return _paginate(client, "/history/transactions")
    except T212HttpError as e:
        logger.error("Failed to fetch transactions: %s", e)
        raise


def fetch_dividends(client: httpx.Client) -> list[dict]:
    """Fetch all dividend payments (paginated)."""
    try:
        return _paginate(client, "/history/dividends")
    except T212HttpError as e:
        logger.error("Failed to fetch dividends: %s", e)
        raise
