"""Unit tests for the pure monitoring rule evaluator and alert state machine."""

from __future__ import annotations

from datetime import datetime, timedelta
from decimal import Decimal

from pulsewatch.domain.evaluator import evaluate_check
from pulsewatch.domain.models import (
    AlertSeverity,
    AlertType,
    CheckStatus,
    HttpResponse,
    MonitorKind,
    MonitorState,
    MonitorTarget,
)


def _uptime_target(**overrides: object) -> MonitorTarget:
    defaults: dict[str, object] = {
        "id": "api-health",
        "name": "API Health",
        "url": "https://api.example.com/health",
        "kind": MonitorKind.UPTIME,
        "expected_status": 200,
        "max_latency_ms": 500.0,
        "required_keyword": "OK",
        "cooldown_seconds": 300,
    }
    defaults.update(overrides)
    return MonitorTarget(**defaults)  # type: ignore[arg-type]


class TestUptimeEvaluation:
    def test_healthy_uptime_returns_up_and_no_alerts(self, fixed_now: datetime) -> None:
        target = _uptime_target()
        response = HttpResponse(
            url=target.url,
            status_code=200,
            body="System status: OK",
            latency_ms=120.5,
            etag='"etag-1"',
        )
        outcome = evaluate_check(target, response, None, now=fixed_now)
        assert outcome.result.status is CheckStatus.UP
        assert outcome.alerts == ()
        assert outcome.next_state.consecutive_failures == 0
        assert outcome.next_state.etag == '"etag-1"'

    def test_missing_keyword_marks_down_and_emits_critical_alert(self, fixed_now: datetime) -> None:
        target = _uptime_target()
        response = HttpResponse(
            url=target.url,
            status_code=200,
            body="Maintenance mode",
            latency_ms=50.0,
        )
        outcome = evaluate_check(target, response, None, now=fixed_now)
        assert outcome.result.status is CheckStatus.DOWN
        assert outcome.result.error is not None
        assert "Required keyword" in outcome.result.error
        assert len(outcome.alerts) == 1
        assert outcome.alerts[0].alert_type is AlertType.DOWN
        assert outcome.alerts[0].severity is AlertSeverity.CRITICAL

    def test_high_latency_marks_degraded_and_warns(self, fixed_now: datetime) -> None:
        target = _uptime_target(max_latency_ms=200.0)
        response = HttpResponse(
            url=target.url,
            status_code=200,
            body="OK",
            latency_ms=450.0,
        )
        outcome = evaluate_check(target, response, None, now=fixed_now)
        assert outcome.result.status is CheckStatus.DEGRADED
        assert len(outcome.alerts) == 1
        assert outcome.alerts[0].alert_type is AlertType.LATENCY_HIGH
        assert outcome.alerts[0].severity is AlertSeverity.WARNING

    def test_cooldown_suppresses_duplicate_down_but_never_suppresses_recovery(
        self,
        fixed_now: datetime,
    ) -> None:
        target = _uptime_target(cooldown_seconds=300)

        first = evaluate_check(target, None, None, now=fixed_now, fetch_error="timeout")
        assert len(first.alerts) == 1
        assert first.alerts[0].alert_type is AlertType.DOWN
        assert first.next_state.consecutive_failures == 1

        # 60s later (inside 300s cooldown): suppressed
        second = evaluate_check(
            target,
            None,
            first.next_state,
            now=fixed_now + timedelta(seconds=60),
            fetch_error="timeout",
        )
        assert second.alerts == ()
        assert second.next_state.consecutive_failures == 2

        # 301s after first alert (cooldown expired): re-alerts
        third = evaluate_check(
            target,
            None,
            second.next_state,
            now=fixed_now + timedelta(seconds=301),
            fetch_error="timeout",
        )
        assert len(third.alerts) == 1
        assert third.alerts[0].alert_type is AlertType.DOWN
        assert third.next_state.consecutive_failures == 3

        # 10s later target recovers: RECOVERED fires immediately despite cooldown!
        recovery = evaluate_check(
            target,
            HttpResponse(url=target.url, status_code=200, body="OK", latency_ms=80.0),
            third.next_state,
            now=fixed_now + timedelta(seconds=311),
        )
        assert recovery.result.status is CheckStatus.UP
        assert recovery.next_state.consecutive_failures == 0
        assert len(recovery.alerts) == 1
        assert recovery.alerts[0].alert_type is AlertType.RECOVERED
        assert recovery.alerts[0].severity is AlertSeverity.INFO

    def test_not_modified_preserves_state_and_emits_recovery_if_previously_down(
        self,
        fixed_now: datetime,
    ) -> None:
        target = _uptime_target(required_keyword=None)
        prev = MonitorState(
            monitor_id=target.id,
            last_status=CheckStatus.DOWN,
            last_content_hash="abc123",
            last_price=Decimal("99.90"),
            etag='"v1"',
            consecutive_failures=2,
        )
        response = HttpResponse(
            url=target.url,
            status_code=304,
            body="",
            latency_ms=25.0,
            not_modified=True,
            etag='"v1"',
        )
        outcome = evaluate_check(target, response, prev, now=fixed_now)
        assert outcome.result.status is CheckStatus.NOT_MODIFIED
        assert outcome.next_state.last_content_hash == "abc123"
        assert outcome.next_state.last_price == Decimal("99.90")
        assert outcome.next_state.consecutive_failures == 0
        assert len(outcome.alerts) == 1
        assert outcome.alerts[0].alert_type is AlertType.RECOVERED


class TestContentEvaluation:
    def test_baseline_then_unchanged_then_changed_emits_diff_alert(
        self,
        fixed_now: datetime,
    ) -> None:
        target = MonitorTarget(
            id="release-notes",
            name="Release Notes",
            url="https://example.com/releases",
            kind=MonitorKind.CONTENT,
            selector="h1",
        )

        # Baseline
        r1 = HttpResponse(url=target.url, status_code=200, body="<h1>v1.0</h1>", latency_ms=40.0)
        o1 = evaluate_check(target, r1, None, now=fixed_now)
        assert o1.result.status is CheckStatus.UP
        assert o1.alerts == ()
        assert o1.next_state.last_content_hash is not None

        # Unchanged
        r2 = HttpResponse(url=target.url, status_code=200, body="<h1>  v1.0 </h1>", latency_ms=35.0)
        o2 = evaluate_check(target, r2, o1.next_state, now=fixed_now + timedelta(minutes=1))
        assert o2.result.status is CheckStatus.UP
        assert o2.alerts == ()

        # Changed
        r3 = HttpResponse(url=target.url, status_code=200, body="<h1>v2.0</h1>", latency_ms=45.0)
        o3 = evaluate_check(target, r3, o2.next_state, now=fixed_now + timedelta(minutes=2))
        assert o3.result.status is CheckStatus.CHANGED
        assert o3.result.diff is not None
        assert "-v1.0" in o3.result.diff
        assert "+v2.0" in o3.result.diff
        assert len(o3.alerts) == 1
        assert o3.alerts[0].alert_type is AlertType.CONTENT_CHANGED

    def test_content_extraction_failure_marks_down(self, fixed_now: datetime) -> None:
        target = MonitorTarget(
            id="broken-selector",
            name="Broken Selector",
            url="https://example.com",
            kind=MonitorKind.CONTENT,
            selector="#missing-id",
        )
        resp = HttpResponse(url=target.url, status_code=200, body="<p>Hello</p>", latency_ms=20.0)
        outcome = evaluate_check(target, resp, None, now=fixed_now)
        assert outcome.result.status is CheckStatus.DOWN
        assert len(outcome.alerts) == 1
        assert outcome.alerts[0].alert_type is AlertType.DOWN


class TestPriceEvaluation:
    def test_price_target_and_percentage_change_rules(self, fixed_now: datetime) -> None:
        target = MonitorTarget(
            id="gpu-price",
            name="GPU Price",
            url="https://shop.example.com/gpu",
            kind=MonitorKind.PRICE,
            selector=".price",
            currency="TRY",
            target_price=Decimal("1000.00"),
            min_change_percent=5.0,
            cooldown_seconds=0,
        )

        # Baseline above target -> UP, no alert
        o1 = evaluate_check(
            target,
            HttpResponse(
                url=target.url,
                status_code=200,
                body="<span class='price'>₺1.200,00</span>",
                latency_ms=50.0,
            ),
            None,
            now=fixed_now,
        )
        assert o1.result.status is CheckStatus.UP
        assert o1.result.price == Decimal("1200.00")
        assert o1.alerts == ()

        # Small 2% drop (1200 -> 1176): CHANGED status, below 5% threshold -> no alert
        o2 = evaluate_check(
            target,
            HttpResponse(
                url=target.url,
                status_code=200,
                body="<span class='price'>₺1.176,00</span>",
                latency_ms=50.0,
            ),
            o1.next_state,
            now=fixed_now + timedelta(minutes=5),
        )
        assert o2.result.status is CheckStatus.CHANGED
        assert o2.result.price == Decimal("1176.00")
        assert o2.alerts == ()

        # Significant 10% drop (1176 -> 1058.40): still above 1000 target, triggers PRICE_CHANGED
        o3 = evaluate_check(
            target,
            HttpResponse(
                url=target.url,
                status_code=200,
                body="<span class='price'>₺1.058,40</span>",
                latency_ms=50.0,
            ),
            o2.next_state,
            now=fixed_now + timedelta(minutes=10),
        )
        assert o3.result.status is CheckStatus.CHANGED
        assert len(o3.alerts) == 1
        assert o3.alerts[0].alert_type is AlertType.PRICE_CHANGED

        # Drops below target_price (990 <= 1000): triggers PRICE_TARGET_MET
        o4 = evaluate_check(
            target,
            HttpResponse(
                url=target.url,
                status_code=200,
                body="<span class='price'>₺990,00</span>",
                latency_ms=50.0,
            ),
            o3.next_state,
            now=fixed_now + timedelta(minutes=15),
        )
        assert o4.result.status is CheckStatus.CHANGED
        assert len(o4.alerts) == 1
        assert o4.alerts[0].alert_type is AlertType.PRICE_TARGET_MET

    def test_unexpected_http_status_marks_down(self, fixed_now: datetime) -> None:
        target = _uptime_target(expected_status=200)
        resp = HttpResponse(url=target.url, status_code=503, body="Unavailable", latency_ms=90.0)
        outcome = evaluate_check(target, resp, None, now=fixed_now)
        assert outcome.result.status is CheckStatus.DOWN
        assert outcome.result.http_status == 503
        assert len(outcome.alerts) == 1
        assert outcome.alerts[0].alert_type is AlertType.DOWN
