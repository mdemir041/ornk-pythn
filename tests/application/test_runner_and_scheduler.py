"""Tests for MonitorRunner concurrency, AsyncScheduler lifecycle, and ReportingService."""

from __future__ import annotations

import asyncio
from collections.abc import Mapping
from datetime import datetime
from pathlib import Path

import pytest

from pulsewatch.application.reporting import ReportingService
from pulsewatch.application.runner import MonitorRunner
from pulsewatch.application.scheduler import AsyncScheduler
from pulsewatch.domain.exceptions import FetchError, NotificationError
from pulsewatch.domain.models import (
    AlertEvent,
    CheckStatus,
    EvaluationOutcome,
    HttpResponse,
    MonitorKind,
    MonitorTarget,
)
from pulsewatch.infrastructure.sqlite_repository import SqliteMonitorRepository


class _ConcurrencyTrackingFetcher:
    def __init__(self, *, delay_seconds: float = 0.03, fail_urls: set[str] | None = None) -> None:
        self._delay_seconds = delay_seconds
        self._fail_urls = fail_urls or set()
        self.active = 0
        self.peak_active = 0
        self.received_etags: list[str | None] = []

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
        self.received_etags.append(etag)
        self.active += 1
        self.peak_active = max(self.peak_active, self.active)
        try:
            await asyncio.sleep(self._delay_seconds)
            if url in self._fail_urls:
                raise FetchError("connection refused", url=url)
            if etag == '"stable-etag"':
                return HttpResponse(
                    url=url,
                    status_code=304,
                    body="",
                    latency_ms=10.0,
                    not_modified=True,
                    etag='"stable-etag"',
                )
            return HttpResponse(
                url=url,
                status_code=200,
                body="OK",
                latency_ms=15.0,
                etag='"stable-etag"',
            )
        finally:
            self.active -= 1


async def test_runner_enforces_max_concurrency_and_isolates_failures(
    tmp_path: Path,
    fixed_now: datetime,
) -> None:
    targets = [
        MonitorTarget(
            id=f"m-{i}",
            name=f"Monitor {i}",
            url=f"https://example.com/{i}",
            kind=MonitorKind.UPTIME,
        )
        for i in range(6)
    ]

    fetcher = _ConcurrencyTrackingFetcher(
        delay_seconds=0.02,
        fail_urls={"https://example.com/2"},
    )
    alerts_seen: list[AlertEvent] = []

    class _SpyNotifier:
        @property
        def name(self) -> str:
            return "spy"

        async def send(self, alert: AlertEvent) -> None:
            alerts_seen.append(alert)

    async with SqliteMonitorRepository(tmp_path / "runner.db") as repo:
        runner = MonitorRunner(
            fetcher=fetcher,
            repository=repo,
            notifier=_SpyNotifier(),
            max_concurrency=2,
            clock=lambda: fixed_now,
        )
        outcomes = await runner.check_many(targets)
        assert [o.result.monitor_id for o in outcomes] == [f"m-{i}" for i in range(6)]
        assert fetcher.peak_active == 2
        assert outcomes[2].result.status is CheckStatus.DOWN
        assert all(outcomes[i].result.status is CheckStatus.UP for i in (0, 1, 3, 4, 5))
        assert len(alerts_seen) == 1

        # Second check on healthy target sends stored ETag and receives 304 Not Modified
        second = await runner.check_one(targets[0])
        assert second.result.status is CheckStatus.NOT_MODIFIED
        assert '"stable-etag"' in fetcher.received_etags

        reporting = ReportingService(repo)
        snapshot = await reporting.get_status_snapshot()
        assert snapshot.total_monitors == 6
        assert snapshot.healthy_monitors == 5
        assert snapshot.unhealthy_monitors == 1


async def test_runner_persists_check_even_if_notifier_raises(
    tmp_path: Path,
    fixed_now: datetime,
) -> None:
    class _BrokenNotifier:
        @property
        def name(self) -> str:
            return "broken"

        async def send(self, alert: AlertEvent) -> None:
            raise NotificationError("webhook down")

    target = MonitorTarget(
        id="down-target",
        name="Down Target",
        url="https://example.com/down",
        kind=MonitorKind.UPTIME,
    )
    fetcher = _ConcurrencyTrackingFetcher(
        delay_seconds=0.0,
        fail_urls={"https://example.com/down"},
    )

    async with SqliteMonitorRepository(tmp_path / "notify_fail.db") as repo:
        runner = MonitorRunner(
            fetcher=fetcher,
            repository=repo,
            notifier=_BrokenNotifier(),
            clock=lambda: fixed_now,
        )
        outcome = await runner.check_one(target)
        assert outcome.result.status is CheckStatus.DOWN
        history = await repo.get_history("down-target")
        assert len(history) == 1


async def test_runner_rejects_invalid_concurrency(tmp_path: Path) -> None:
    async with SqliteMonitorRepository(tmp_path / "c.db") as repo:
        with pytest.raises(ValueError, match="at least 1"):
            MonitorRunner(
                fetcher=_ConcurrencyTrackingFetcher(),
                repository=repo,
                max_concurrency=0,
            )


async def test_scheduler_runs_bounded_cycles_and_stops_promptly(
    tmp_path: Path,
    fixed_now: datetime,
) -> None:
    target = MonitorTarget(
        id="fast-target",
        name="Fast Target",
        url="https://example.com/fast",
        kind=MonitorKind.UPTIME,
        interval_seconds=60,
    )
    fetcher = _ConcurrencyTrackingFetcher(delay_seconds=0.0)
    recorded: list[EvaluationOutcome] = []
    stop_event = asyncio.Event()

    def _on_outcome(outcome: EvaluationOutcome) -> None:
        recorded.append(outcome)
        stop_event.set()

    async with SqliteMonitorRepository(tmp_path / "sched.db") as repo:
        runner = MonitorRunner(
            fetcher=fetcher,
            repository=repo,
            clock=lambda: fixed_now,
        )
        scheduler = AsyncScheduler(runner, on_outcome=_on_outcome)
        # Even though interval is 60s, stop_event triggers immediate exit right after cycle 1.
        await asyncio.wait_for(
            scheduler.run([target], stop_event=stop_event, max_cycles_per_target=5),
            timeout=2.0,
        )

    assert len(recorded) == 1
    assert recorded[0].result.monitor_id == "fast-target"
