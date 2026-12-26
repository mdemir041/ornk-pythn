"""Tests for HttpxFetcher retries, conditional headers, and error handling."""

from __future__ import annotations

import httpx
import pytest

from pulsewatch.domain.exceptions import FetchError
from pulsewatch.infrastructure.http_fetcher import HttpxFetcher


async def test_fetch_sends_conditional_headers_and_handles_304() -> None:
    captured_headers: dict[str, str] = {}

    def _handler(request: httpx.Request) -> httpx.Response:
        captured_headers.update(dict(request.headers))
        return httpx.Response(304, headers={"ETag": '"v1"'})

    transport = httpx.MockTransport(_handler)
    async with httpx.AsyncClient(transport=transport) as client:
        fetcher = HttpxFetcher(client=client, base_backoff_seconds=0.0)
        response = await fetcher.fetch(
            "https://example.com/feed",
            timeout_seconds=5.0,
            etag='"v1"',
            last_modified="Mon, 15 Jun 2026 10:00:00 GMT",
        )

    assert response.status_code == 304
    assert response.not_modified is True
    assert response.body == ""
    assert response.etag == '"v1"'
    assert captured_headers["if-none-match"] == '"v1"'
    assert captured_headers["if-modified-since"] == "Mon, 15 Jun 2026 10:00:00 GMT"


async def test_fetch_retries_transient_503_then_succeeds() -> None:
    attempts = 0

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        if attempts < 3:
            return httpx.Response(503, text="Service Unavailable")
        return httpx.Response(200, text="Recovered", headers={"ETag": '"v2"'})

    transport = httpx.MockTransport(_handler)
    async with httpx.AsyncClient(transport=transport) as client:
        fetcher = HttpxFetcher(client=client, base_backoff_seconds=0.0)
        response = await fetcher.fetch(
            "https://example.com/flaky",
            timeout_seconds=5.0,
            retries=2,
        )

    assert attempts == 3
    assert response.status_code == 200
    assert response.body == "Recovered"
    assert response.etag == '"v2"'


async def test_fetch_does_not_retry_non_transient_404() -> None:
    attempts = 0

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        return httpx.Response(404, text="Not Found")

    transport = httpx.MockTransport(_handler)
    async with httpx.AsyncClient(transport=transport) as client:
        fetcher = HttpxFetcher(client=client, base_backoff_seconds=0.0)
        response = await fetcher.fetch(
            "https://example.com/missing",
            timeout_seconds=5.0,
            retries=3,
        )

    assert attempts == 1
    assert response.status_code == 404


async def test_fetch_raises_fetch_error_after_exhausting_timeout_retries() -> None:
    attempts = 0

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal attempts
        attempts += 1
        raise httpx.ReadTimeout("timed out")

    transport = httpx.MockTransport(_handler)
    async with httpx.AsyncClient(transport=transport) as client:
        fetcher = HttpxFetcher(client=client, base_backoff_seconds=0.0)
        with pytest.raises(FetchError, match="3 attempt"):
            await fetcher.fetch("https://example.com/slow", timeout_seconds=1.0, retries=2)

    assert attempts == 3
