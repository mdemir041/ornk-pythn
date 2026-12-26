"""Monitor repository port definition."""

from typing import Protocol

from pulsewatch.domain.models import (
    AlertEvent,
    CheckResult,
    EvaluationOutcome,
    MonitorState,
    MonitorSummary,
)


class MonitorRepository(Protocol):
    """Port for persisting and querying monitoring state, checks, and alerts."""

    async def initialize(self) -> None:
        """Initialize backing storage and ensure schema exists."""
        ...

    async def get_state(self, monitor_id: str) -> MonitorState | None:
        """Retrieve the latest persisted state for a monitor."""
        ...

    async def save_outcome(self, outcome: EvaluationOutcome) -> None:
        """Atomically persist check result, updated state, and emitted alerts."""
        ...

    async def get_history(self, monitor_id: str, *, limit: int = 20) -> list[CheckResult]:
        """Return recent check results for a monitor ordered newest first."""
        ...

    async def get_recent_alerts(
        self,
        *,
        monitor_id: str | None = None,
        limit: int = 20,
    ) -> list[AlertEvent]:
        """Return recent alert events ordered newest first."""
        ...

    async def get_summaries(
        self,
        *,
        monitor_id: str | None = None,
    ) -> list[MonitorSummary]:
        """Return aggregated metrics per monitor."""
        ...
