"""Tests for SqliteMonitorRepository persistence, ordering, and analytics."""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal
from pathlib import Path

from pulsewatch.domain.models import (
    AlertEvent,
    AlertSeverity,
    AlertType,
    CheckResult,
    CheckStatus,
    EvaluationOutcome,
    MonitorKind,
    MonitorState,
)
from pulsewatch.infrastructure.sqlite_repository import SqliteMonitorRepository


def _make_outcome(
    *,
    monitor_id: str,
    checked_at: datetime,
    status: CheckStatus,
    latency_ms: float | None,
    price: Decimal | None = None,
    alert: AlertEvent | None = None,
) -> EvaluationOutcome:
    result = CheckResult(
        monitor_id=monitor_id,
        monitor_name=f"Name {monitor_id}",
        kind=MonitorKind.PRICE if price is not None else MonitorKind.UPTIME,
        url=f"https://example.com/{monitor_id}",
        status=status,
        checked_at=checked_at,
        http_status=200 if status is not CheckStatus.DOWN else 500,
        latency_ms=latency_ms,
        price=price,
        error="500 error" if status is CheckStatus.DOWN else None,
    )
    state = MonitorState(
        monitor_id=monitor_id,
        last_status=status,
        last_checked_at=checked_at,
        last_alerted_at=alert.triggered_at if alert else None,
        last_alert_type=alert.alert_type if alert else None,
        last_price=price,
        consecutive_failures=1 if status is CheckStatus.DOWN else 0,
    )
    return EvaluationOutcome(
        result=result,
        next_state=state,
        alerts=(alert,) if alert else (),
    )


async def test_sqlite_repository_roundtrip_history_alerts_and_summaries(
    tmp_path: Path,
    fixed_now: datetime,
) -> None:
    db_path = tmp_path / "pulsewatch.db"

    async with SqliteMonitorRepository(db_path) as repo:
        assert await repo.get_state("laptop-price") is None

        alert = AlertEvent(
            monitor_id="laptop-price",
            monitor_name="Name laptop-price",
            url="https://example.com/laptop-price",
            alert_type=AlertType.PRICE_TARGET_MET,
            severity=AlertSeverity.WARNING,
            title="Price target hit",
            message="Dropped to 950",
            triggered_at=fixed_now + timedelta(minutes=2),
            metadata={"price": "950"},
        )

        outcomes = [
            _make_outcome(
                monitor_id="laptop-price",
                checked_at=fixed_now,
                status=CheckStatus.UP,
                latency_ms=100.0,
                price=Decimal("1200.00"),
            ),
            _make_outcome(
                monitor_id="laptop-price",
                checked_at=fixed_now + timedelta(minutes=1),
                status=CheckStatus.DOWN,
                latency_ms=400.0,
                price=None,
            ),
            _make_outcome(
                monitor_id="laptop-price",
                checked_at=fixed_now + timedelta(minutes=2),
                status=CheckStatus.CHANGED,
                latency_ms=200.0,
                price=Decimal("950.00"),
                alert=alert,
            ),
        ]

        for outcome in outcomes:
            await repo.save_outcome(outcome)

        state = await repo.get_state("laptop-price")
        assert state is not None
        assert state.last_status is CheckStatus.CHANGED
        assert state.last_price == Decimal("950.00")
        assert state.last_alert_type is AlertType.PRICE_TARGET_MET

        history = await repo.get_history("laptop-price", limit=2)
        assert len(history) == 2
        assert history[0].checked_at == fixed_now + timedelta(minutes=2)
        assert history[1].checked_at == fixed_now + timedelta(minutes=1)

        alerts = await repo.get_recent_alerts(monitor_id="laptop-price")
        assert len(alerts) == 1
        assert alerts[0].metadata["price"] == "950"

        summaries = await repo.get_summaries()
        assert len(summaries) == 1
        summary = summaries[0]
        assert summary.total_checks == 3
        assert summary.successful_checks == 2
        assert summary.uptime_percent == 66.67
        assert summary.avg_latency_ms == 233.33
        assert summary.p95_latency_ms == 400.0
        assert summary.last_price == Decimal("950.00")
        assert summary.min_price == Decimal("950.00")
        assert summary.max_price == Decimal("1200.00")
        assert summary.total_alerts == 1
