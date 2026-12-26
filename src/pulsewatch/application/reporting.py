"""Reporting and analytics application service."""

from __future__ import annotations

from dataclasses import dataclass

from pulsewatch.domain.models import AlertEvent, CheckResult, CheckStatus, MonitorSummary
from pulsewatch.ports.repository import MonitorRepository


@dataclass(slots=True, frozen=True)
class StatusSnapshot:
    """Aggregated status view combining monitor metrics and recent alerts."""

    summaries: tuple[MonitorSummary, ...]
    recent_alerts: tuple[AlertEvent, ...]

    @property
    def total_monitors(self) -> int:
        return len(self.summaries)

    @property
    def healthy_monitors(self) -> int:
        return sum(
            1
            for item in self.summaries
            if item.last_status in {CheckStatus.UP, CheckStatus.CHANGED, CheckStatus.NOT_MODIFIED}
        )

    @property
    def unhealthy_monitors(self) -> int:
        return sum(
            1
            for item in self.summaries
            if item.last_status in {CheckStatus.DOWN, CheckStatus.DEGRADED}
        )


class ReportingService:
    """Queries persisted monitoring history to produce operational summaries."""

    def __init__(self, repository: MonitorRepository) -> None:
        self._repository = repository

    async def get_status_snapshot(
        self,
        *,
        monitor_id: str | None = None,
        alert_limit: int = 10,
    ) -> StatusSnapshot:
        """Build a combined status snapshot of monitor metrics and latest alerts."""
        summaries = await self._repository.get_summaries(monitor_id=monitor_id)
        alerts = await self._repository.get_recent_alerts(
            monitor_id=monitor_id,
            limit=alert_limit,
        )
        return StatusSnapshot(
            summaries=tuple(summaries),
            recent_alerts=tuple(alerts),
        )

    async def get_history(self, monitor_id: str, *, limit: int = 20) -> list[CheckResult]:
        """Fetch recent check history for a single monitor."""
        return await self._repository.get_history(monitor_id, limit=limit)
