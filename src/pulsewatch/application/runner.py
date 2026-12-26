"""Bounded-concurrency monitor check runner."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Callable, Sequence
from datetime import UTC, datetime

from pulsewatch.domain.evaluator import evaluate_check
from pulsewatch.domain.exceptions import FetchError, NotificationError
from pulsewatch.domain.models import (
    CheckStatus,
    EvaluationOutcome,
    HttpResponse,
    MonitorTarget,
)
from pulsewatch.ports.fetcher import HttpFetcher
from pulsewatch.ports.notifier import Notifier
from pulsewatch.ports.repository import MonitorRepository

logger = logging.getLogger(__name__)


def _utc_now() -> datetime:
    return datetime.now(tz=UTC)


class MonitorRunner:
    """Executes web checks concurrently while enforcing bounded parallelism."""

    def __init__(
        self,
        *,
        fetcher: HttpFetcher,
        repository: MonitorRepository,
        notifier: Notifier | None = None,
        max_concurrency: int = 10,
        clock: Callable[[], datetime] = _utc_now,
    ) -> None:
        if max_concurrency < 1:
            raise ValueError("max_concurrency must be at least 1.")
        self._fetcher = fetcher
        self._repository = repository
        self._notifier = notifier
        self._semaphore = asyncio.Semaphore(max_concurrency)
        self._clock = clock

    async def check_one(self, target: MonitorTarget) -> EvaluationOutcome:
        """Execute, evaluate, persist, and alert for a single monitor target."""
        async with self._semaphore:
            previous_state = await self._repository.get_state(target.id)
            use_conditional = (
                previous_state is not None
                and previous_state.last_status is not CheckStatus.DOWN
                and target.required_keyword is None
            )

            response: HttpResponse | None = None
            fetch_error: str | None = None
            try:
                response = await self._fetcher.fetch(
                    target.url,
                    timeout_seconds=target.timeout_seconds,
                    retries=target.retries,
                    headers=target.headers,
                    etag=previous_state.etag if use_conditional and previous_state else None,
                    last_modified=(
                        previous_state.last_modified if use_conditional and previous_state else None
                    ),
                )
            except FetchError as exc:
                fetch_error = str(exc)
                logger.warning("Fetch failed for monitor '%s': %s", target.id, fetch_error)

            outcome = evaluate_check(
                target,
                response,
                previous_state,
                now=self._clock(),
                fetch_error=fetch_error,
            )
            await self._repository.save_outcome(outcome)

            if self._notifier is not None:
                for alert in outcome.alerts:
                    try:
                        await self._notifier.send(alert)
                    except NotificationError as exc:
                        logger.error(
                            "Notification error for monitor '%s' alert '%s': %s",
                            target.id,
                            alert.alert_type.value,
                            exc,
                        )

            return outcome

    async def check_many(self, targets: Sequence[MonitorTarget]) -> list[EvaluationOutcome]:
        """Run checks across multiple targets concurrently, preserving input order."""
        if not targets:
            return []
        tasks = [self.check_one(target) for target in targets]
        return list(await asyncio.gather(*tasks))
