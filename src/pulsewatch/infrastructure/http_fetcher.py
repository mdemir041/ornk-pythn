"""Async HTTP fetcher adapter powered by httpx with retries and conditional requests."""

from __future__ import annotations

import asyncio
import logging
import secrets
import time
from collections.abc import Mapping
from types import TracebackType

import httpx

from pulsewatch.domain.exceptions import FetchError
from pulsewatch.domain.models import HttpResponse

logger = logging.getLogger(__name__)

_RETRYABLE_STATUS_CODES: frozenset[int] = frozenset({408, 429, 500, 502, 503, 504})


class HttpxFetcher:
    """Resilient async HTTP fetcher with exponential backoff, jitter, and ETag support."""

    def __init__(
        self,
        *,
        client: httpx.AsyncClient | None = None,
        user_agent: str = "PulseWatch/0.1.0",
        base_backoff_seconds: float = 0.5,
        max_backoff_seconds: float = 8.0,
    ) -> None:
        self._external_client = client
        self._client: httpx.AsyncClient | None = client
        self._user_agent = user_agent
        self._base_backoff_seconds = base_backoff_seconds
        self._max_backoff_seconds = max_backoff_seconds

    async def __aenter__(self) -> HttpxFetcher:
        if self._client is None:
            self._client = httpx.AsyncClient(
                follow_redirects=True,
                headers={"User-Agent": self._user_agent},
            )
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        await self.close()

    async def close(self) -> None:
        """Close the internally managed AsyncClient if owned by this fetcher."""
        if self._client is not None and self._external_client is None:
            await self._client.aclose()
            self._client = None

    def _get_client(self) -> httpx.AsyncClient:
        if self._client is None:
            self._client = httpx.AsyncClient(
                follow_redirects=True,
                headers={"User-Agent": self._user_agent},
            )
        return self._client

    async def fetch(
        self,
        url: str,
        *,
        timeout_seconds: float,
        retries: int = 2,
        headers: Mapping[str, str] | None = None,
        etag: str | None = None,
        last_modified: str | None = None,
    ) -> HttpResponse:
        """Execute an HTTP GET request with retry backoff and conditional headers."""
        request_headers: dict[str, str] = {"User-Agent": self._user_agent}
        if headers:
            request_headers.update(headers)
        if etag:
            request_headers["If-None-Match"] = etag
        if last_modified:
            request_headers["If-Modified-Since"] = last_modified

        client = self._get_client()
        attempts = retries + 1
        last_error: str = "Unknown HTTP error"
        last_status: int | None = None

        for attempt in range(attempts):
            started = time.perf_counter()
            try:
                response = await client.get(
                    url,
                    headers=request_headers,
                    timeout=timeout_seconds,
                )
                latency_ms = (time.perf_counter() - started) * 1000.0
                last_status = response.status_code

                if response.status_code in _RETRYABLE_STATUS_CODES and attempt < attempts - 1:
                    last_error = f"Transient HTTP {response.status_code}"
                    logger.debug(
                        "Retryable HTTP %s for %s (attempt %d/%d)",
                        response.status_code,
                        url,
                        attempt + 1,
                        attempts,
                    )
                    await self._sleep_backoff(attempt)
                    continue

                normalized_headers = {k.lower(): v for k, v in response.headers.items()}
                return HttpResponse(
                    url=str(response.url),
                    status_code=response.status_code,
                    body="" if response.status_code == 304 else response.text,
                    latency_ms=latency_ms,
                    headers=normalized_headers,
                    not_modified=response.status_code == 304,
                    etag=normalized_headers.get("etag"),
                    last_modified=normalized_headers.get("last-modified"),
                )
            except (
                httpx.TimeoutException,
                httpx.NetworkError,
                httpx.RemoteProtocolError,
            ) as exc:
                last_error = f"{type(exc).__name__}: {exc}"
                logger.debug(
                    "HTTP request error for %s (attempt %d/%d): %s",
                    url,
                    attempt + 1,
                    attempts,
                    last_error,
                )
                if attempt < attempts - 1:
                    await self._sleep_backoff(attempt)
                    continue
                raise FetchError(
                    f"Request failed after {attempts} attempt(s): {last_error}",
                    url=url,
                    status_code=last_status,
                ) from exc
            except httpx.HTTPError as exc:
                raise FetchError(
                    f"HTTP error: {exc}",
                    url=url,
                    status_code=last_status,
                ) from exc

        raise FetchError(
            f"Request failed after {attempts} attempt(s): {last_error}",
            url=url,
            status_code=last_status,
        )

    async def _sleep_backoff(self, attempt: int) -> None:
        if self._base_backoff_seconds <= 0:
            return
        exponential = min(self._max_backoff_seconds, self._base_backoff_seconds * (2**attempt))
        jitter = (secrets.randbelow(250) / 1000.0) * exponential
        await asyncio.sleep(exponential + jitter)
