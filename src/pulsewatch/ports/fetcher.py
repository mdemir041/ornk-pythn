"""HTTP fetcher port definition."""

from collections.abc import Mapping
from typing import Protocol

from pulsewatch.domain.models import HttpResponse


class HttpFetcher(Protocol):
    """Port for executing asynchronous HTTP GET requests."""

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
        """Fetch the target URL and return a normalized HttpResponse."""
        ...
