"""httpx client wrapper with retry/backoff/rate-limit handling via tenacity."""

import logging

import httpx
from tenacity import (
    retry,
    retry_if_exception,
    stop_after_attempt,
    wait_exponential_jitter,
)

logger = logging.getLogger(__name__)


class T212HttpError(Exception):
    """Raised for non-retryable T212 API errors."""

    def __init__(self, status_code: int, message: str):
        self.status_code = status_code
        super().__init__(f"HTTP {status_code}: {message}")


class T212RetryableError(Exception):
    """Raised for retryable errors (429, 5xx)."""

    def __init__(self, status_code: int, message: str, retry_after: float | None = None):
        self.status_code = status_code
        self.retry_after = retry_after
        super().__init__(f"HTTP {status_code}: {message}")


def _is_retryable(exc: BaseException) -> bool:
    return isinstance(exc, T212RetryableError)


def create_client(api_key: str, base_url: str) -> httpx.Client:
    """Create an httpx client configured for the T212 API (Bearer token)."""
    return httpx.Client(
        base_url=base_url,
        headers={
            "Authorization": f"Bearer {api_key}",
            "Content-Type": "application/json",
        },
        timeout=30.0,
    )


@retry(
    retry=retry_if_exception(_is_retryable),
    stop=stop_after_attempt(5),
    wait=wait_exponential_jitter(initial=2, max=60, jitter=0.5),
    reraise=True,
)
def request_with_retry(client: httpx.Client, method: str, url: str, **kwargs) -> httpx.Response:
    """Make an HTTP request with automatic retry on 429 and 5xx errors."""
    response = client.request(method, url, **kwargs)

    if response.status_code == 200:
        return response

    if response.status_code == 429:
        retry_after = response.headers.get("Retry-After")
        raise T212RetryableError(
            429,
            "Rate limited",
            retry_after=float(retry_after) if retry_after else None,
        )

    if response.status_code >= 500:
        raise T212RetryableError(response.status_code, response.text)

    if response.status_code in (401, 403):
        msg = f"Authentication/permission error: {response.text}"
        raise T212HttpError(response.status_code, msg)

    if response.status_code == 404:
        logger.warning("Endpoint returned 404: %s %s", method, url)
        raise T212HttpError(404, f"Not found: {url}")

    # 400 and other client errors
    raise T212HttpError(response.status_code, response.text)
