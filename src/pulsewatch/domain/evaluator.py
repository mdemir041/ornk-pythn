"""Pure monitoring rule evaluator and alert state machine."""

from __future__ import annotations

from datetime import datetime
from decimal import Decimal

from pulsewatch.domain.exceptions import ExtractionError
from pulsewatch.domain.models import (
    AlertEvent,
    AlertSeverity,
    AlertType,
    CheckResult,
    CheckStatus,
    EvaluationOutcome,
    HttpResponse,
    MonitorKind,
    MonitorState,
    MonitorTarget,
)
from pulsewatch.domain.parsers import (
    build_unified_diff,
    compute_content_hash,
    extract_content,
    parse_price,
)

_MAX_PREVIEW_LENGTH = 8000


def evaluate_check(
    target: MonitorTarget,
    response: HttpResponse | None,
    previous_state: MonitorState | None,
    *,
    now: datetime,
    fetch_error: str | None = None,
) -> EvaluationOutcome:
    """Evaluate a monitor check against its rules and prior state.

    Pure function with no side effects: computes the check record, next persisted
    state snapshot, and any deduplicated/cooldown-filtered alerts to emit.
    """
    prev = previous_state or MonitorState(monitor_id=target.id)

    if fetch_error is not None or response is None:
        return _build_down_outcome(
            target=target,
            prev=prev,
            now=now,
            error=fetch_error or "Unknown fetch failure",
            http_status=response.status_code if response is not None else None,
            latency_ms=response.latency_ms if response is not None else None,
        )

    if response.not_modified:
        return _evaluate_not_modified(target=target, response=response, prev=prev, now=now)

    if response.status_code != target.expected_status:
        return _build_down_outcome(
            target=target,
            prev=prev,
            now=now,
            error=f"Expected HTTP {target.expected_status}, received HTTP {response.status_code}",
            http_status=response.status_code,
            latency_ms=response.latency_ms,
        )

    if target.kind is MonitorKind.UPTIME:
        return _evaluate_uptime(target=target, response=response, prev=prev, now=now)
    if target.kind is MonitorKind.CONTENT:
        return _evaluate_content(target=target, response=response, prev=prev, now=now)
    return _evaluate_price(target=target, response=response, prev=prev, now=now)


def _can_emit_alert(
    prev: MonitorState,
    alert_type: AlertType,
    now: datetime,
    cooldown_seconds: int,
) -> bool:
    """Determine whether an alert should fire respecting per-monitor cooldown."""
    if alert_type is AlertType.RECOVERED:
        return True
    if prev.last_alerted_at is None or prev.last_alert_type is not alert_type:
        return True
    elapsed = (now - prev.last_alerted_at).total_seconds()
    return elapsed >= cooldown_seconds


def _maybe_recovery_alert(
    target: MonitorTarget,
    prev: MonitorState,
    now: datetime,
    latency_ms: float,
) -> AlertEvent | None:
    if prev.last_status is not CheckStatus.DOWN:
        return None
    return AlertEvent(
        monitor_id=target.id,
        monitor_name=target.name,
        url=target.url,
        alert_type=AlertType.RECOVERED,
        severity=AlertSeverity.INFO,
        title=f"[RECOVERED] {target.name}",
        message=(
            f"Target '{target.name}' is back online after {prev.consecutive_failures} "
            f"failed check(s) (latency: {latency_ms:.1f} ms)."
        ),
        triggered_at=now,
        metadata={
            "previous_failures": prev.consecutive_failures,
            "latency_ms": round(latency_ms, 2),
        },
    )


def _finalize_alerts(
    target: MonitorTarget,
    prev: MonitorState,
    candidates: list[AlertEvent],
    now: datetime,
) -> tuple[tuple[AlertEvent, ...], datetime | None, AlertType | None]:
    emitted: list[AlertEvent] = []
    last_alerted_at = prev.last_alerted_at
    last_alert_type = prev.last_alert_type

    for candidate in candidates:
        if _can_emit_alert(prev, candidate.alert_type, now, target.cooldown_seconds):
            emitted.append(candidate)
            last_alerted_at = now
            last_alert_type = candidate.alert_type

    return tuple(emitted), last_alerted_at, last_alert_type


def _build_down_outcome(
    *,
    target: MonitorTarget,
    prev: MonitorState,
    now: datetime,
    error: str,
    http_status: int | None,
    latency_ms: float | None,
) -> EvaluationOutcome:
    consecutive_failures = prev.consecutive_failures + 1
    result = CheckResult(
        monitor_id=target.id,
        monitor_name=target.name,
        kind=target.kind,
        url=target.url,
        status=CheckStatus.DOWN,
        checked_at=now,
        http_status=http_status,
        latency_ms=latency_ms,
        error=error,
    )

    candidate = AlertEvent(
        monitor_id=target.id,
        monitor_name=target.name,
        url=target.url,
        alert_type=AlertType.DOWN,
        severity=AlertSeverity.CRITICAL,
        title=f"[DOWN] {target.name}",
        message=f"Target '{target.name}' failed check #{consecutive_failures}: {error}",
        triggered_at=now,
        metadata={
            "http_status": http_status,
            "consecutive_failures": consecutive_failures,
            "error": error,
        },
    )
    alerts, last_alerted_at, last_alert_type = _finalize_alerts(target, prev, [candidate], now)

    next_state = MonitorState(
        monitor_id=target.id,
        last_status=CheckStatus.DOWN,
        last_checked_at=now,
        last_alerted_at=last_alerted_at,
        last_alert_type=last_alert_type,
        last_content_hash=prev.last_content_hash,
        last_content_preview=prev.last_content_preview,
        last_price=prev.last_price,
        etag=prev.etag,
        last_modified=prev.last_modified,
        consecutive_failures=consecutive_failures,
    )
    return EvaluationOutcome(result=result, next_state=next_state, alerts=alerts)


def _evaluate_not_modified(
    *,
    target: MonitorTarget,
    response: HttpResponse,
    prev: MonitorState,
    now: datetime,
) -> EvaluationOutcome:
    candidates: list[AlertEvent] = []
    recovery = _maybe_recovery_alert(target, prev, now, response.latency_ms)
    if recovery is not None:
        candidates.append(recovery)

    alerts, last_alerted_at, last_alert_type = _finalize_alerts(target, prev, candidates, now)
    result = CheckResult(
        monitor_id=target.id,
        monitor_name=target.name,
        kind=target.kind,
        url=target.url,
        status=CheckStatus.NOT_MODIFIED,
        checked_at=now,
        http_status=response.status_code,
        latency_ms=response.latency_ms,
        content_hash=prev.last_content_hash,
        price=prev.last_price,
        not_modified=True,
    )
    next_state = MonitorState(
        monitor_id=target.id,
        last_status=CheckStatus.NOT_MODIFIED,
        last_checked_at=now,
        last_alerted_at=last_alerted_at,
        last_alert_type=last_alert_type,
        last_content_hash=prev.last_content_hash,
        last_content_preview=prev.last_content_preview,
        last_price=prev.last_price,
        etag=response.etag or prev.etag,
        last_modified=response.last_modified or prev.last_modified,
        consecutive_failures=0,
    )
    return EvaluationOutcome(result=result, next_state=next_state, alerts=alerts)


def _evaluate_uptime(
    *,
    target: MonitorTarget,
    response: HttpResponse,
    prev: MonitorState,
    now: datetime,
) -> EvaluationOutcome:
    if target.required_keyword is not None and target.required_keyword not in response.body:
        return _build_down_outcome(
            target=target,
            prev=prev,
            now=now,
            error=f"Required keyword not found: {target.required_keyword!r}",
            http_status=response.status_code,
            latency_ms=response.latency_ms,
        )

    candidates: list[AlertEvent] = []
    recovery = _maybe_recovery_alert(target, prev, now, response.latency_ms)
    if recovery is not None:
        candidates.append(recovery)

    status = CheckStatus.UP
    if target.max_latency_ms is not None and response.latency_ms > target.max_latency_ms:
        status = CheckStatus.DEGRADED
        candidates.append(
            AlertEvent(
                monitor_id=target.id,
                monitor_name=target.name,
                url=target.url,
                alert_type=AlertType.LATENCY_HIGH,
                severity=AlertSeverity.WARNING,
                title=f"[SLOW] {target.name}",
                message=(
                    f"Latency {response.latency_ms:.1f} ms exceeded threshold "
                    f"{target.max_latency_ms:.1f} ms."
                ),
                triggered_at=now,
                metadata={
                    "latency_ms": round(response.latency_ms, 2),
                    "threshold_ms": target.max_latency_ms,
                },
            )
        )

    alerts, last_alerted_at, last_alert_type = _finalize_alerts(target, prev, candidates, now)
    result = CheckResult(
        monitor_id=target.id,
        monitor_name=target.name,
        kind=target.kind,
        url=target.url,
        status=status,
        checked_at=now,
        http_status=response.status_code,
        latency_ms=response.latency_ms,
    )
    next_state = MonitorState(
        monitor_id=target.id,
        last_status=status,
        last_checked_at=now,
        last_alerted_at=last_alerted_at,
        last_alert_type=last_alert_type,
        last_content_hash=prev.last_content_hash,
        last_content_preview=prev.last_content_preview,
        last_price=prev.last_price,
        etag=response.etag or prev.etag,
        last_modified=response.last_modified or prev.last_modified,
        consecutive_failures=0,
    )
    return EvaluationOutcome(result=result, next_state=next_state, alerts=alerts)


def _evaluate_content(
    *,
    target: MonitorTarget,
    response: HttpResponse,
    prev: MonitorState,
    now: datetime,
) -> EvaluationOutcome:
    try:
        extracted = extract_content(
            response.body,
            selector=target.selector,
            json_path=target.json_path,
            ignore_whitespace=target.ignore_whitespace,
        )
    except ExtractionError as exc:
        return _build_down_outcome(
            target=target,
            prev=prev,
            now=now,
            error=str(exc),
            http_status=response.status_code,
            latency_ms=response.latency_ms,
        )

    content_hash = compute_content_hash(extracted)
    preview = extracted[:_MAX_PREVIEW_LENGTH]

    candidates: list[AlertEvent] = []
    recovery = _maybe_recovery_alert(target, prev, now, response.latency_ms)
    if recovery is not None:
        candidates.append(recovery)

    status = CheckStatus.UP
    diff_text: str | None = None
    if prev.last_content_hash is not None and prev.last_content_hash != content_hash:
        status = CheckStatus.CHANGED
        diff_text = build_unified_diff(prev.last_content_preview or "", preview)
        candidates.append(
            AlertEvent(
                monitor_id=target.id,
                monitor_name=target.name,
                url=target.url,
                alert_type=AlertType.CONTENT_CHANGED,
                severity=AlertSeverity.INFO,
                title=f"[CHANGED] {target.name}",
                message=f"Monitored content changed for '{target.name}'.",
                triggered_at=now,
                metadata={
                    "previous_hash": prev.last_content_hash[:12],
                    "current_hash": content_hash[:12],
                    "diff": diff_text,
                },
            )
        )

    alerts, last_alerted_at, last_alert_type = _finalize_alerts(target, prev, candidates, now)
    result = CheckResult(
        monitor_id=target.id,
        monitor_name=target.name,
        kind=target.kind,
        url=target.url,
        status=status,
        checked_at=now,
        http_status=response.status_code,
        latency_ms=response.latency_ms,
        content_hash=content_hash,
        extracted_value=preview[:500],
        diff=diff_text,
    )
    next_state = MonitorState(
        monitor_id=target.id,
        last_status=status,
        last_checked_at=now,
        last_alerted_at=last_alerted_at,
        last_alert_type=last_alert_type,
        last_content_hash=content_hash,
        last_content_preview=preview,
        last_price=prev.last_price,
        etag=response.etag or prev.etag,
        last_modified=response.last_modified or prev.last_modified,
        consecutive_failures=0,
    )
    return EvaluationOutcome(result=result, next_state=next_state, alerts=alerts)


def _evaluate_price(
    *,
    target: MonitorTarget,
    response: HttpResponse,
    prev: MonitorState,
    now: datetime,
) -> EvaluationOutcome:
    try:
        extracted = extract_content(
            response.body,
            selector=target.selector,
            json_path=target.json_path,
            ignore_whitespace=target.ignore_whitespace,
        )
        current_price = parse_price(extracted)
    except ExtractionError as exc:
        return _build_down_outcome(
            target=target,
            prev=prev,
            now=now,
            error=str(exc),
            http_status=response.status_code,
            latency_ms=response.latency_ms,
        )

    candidates: list[AlertEvent] = []
    recovery = _maybe_recovery_alert(target, prev, now, response.latency_ms)
    if recovery is not None:
        candidates.append(recovery)

    prev_price = prev.last_price
    price_changed = prev_price is not None and current_price != prev_price
    change_percent = _compute_change_percent(prev_price, current_price)
    status = CheckStatus.CHANGED if price_changed else CheckStatus.UP

    if target.target_price is not None and current_price <= target.target_price:
        candidates.append(
            AlertEvent(
                monitor_id=target.id,
                monitor_name=target.name,
                url=target.url,
                alert_type=AlertType.PRICE_TARGET_MET,
                severity=AlertSeverity.WARNING,
                title=f"[PRICE TARGET] {target.name}: {current_price} {target.currency}",
                message=(
                    f"Price {current_price} {target.currency} reached or dropped below "
                    f"target {target.target_price} {target.currency}."
                ),
                triggered_at=now,
                metadata={
                    "price": str(current_price),
                    "target_price": str(target.target_price),
                    "previous_price": str(prev_price) if prev_price is not None else None,
                    "currency": target.currency,
                    "change_percent": round(change_percent, 2)
                    if change_percent is not None
                    else None,
                },
            )
        )
    elif price_changed and (
        target.min_change_percent is None
        or (change_percent is not None and abs(change_percent) >= target.min_change_percent)
    ):
        direction = "dropped" if (prev_price is not None and current_price < prev_price) else "rose"
        pct_text = f" ({change_percent:+.2f}%)" if change_percent is not None else ""
        candidates.append(
            AlertEvent(
                monitor_id=target.id,
                monitor_name=target.name,
                url=target.url,
                alert_type=AlertType.PRICE_CHANGED,
                severity=AlertSeverity.WARNING,
                title=(
                    f"[PRICE {direction.upper()}] {target.name}: {current_price} {target.currency}"
                ),
                message=(
                    f"Price {direction} from {prev_price} to {current_price} "
                    f"{target.currency}{pct_text}."
                ),
                triggered_at=now,
                metadata={
                    "price": str(current_price),
                    "previous_price": str(prev_price),
                    "currency": target.currency,
                    "change_percent": round(change_percent, 2)
                    if change_percent is not None
                    else None,
                },
            )
        )

    alerts, last_alerted_at, last_alert_type = _finalize_alerts(target, prev, candidates, now)
    result = CheckResult(
        monitor_id=target.id,
        monitor_name=target.name,
        kind=target.kind,
        url=target.url,
        status=status,
        checked_at=now,
        http_status=response.status_code,
        latency_ms=response.latency_ms,
        extracted_value=extracted[:200],
        price=current_price,
    )
    next_state = MonitorState(
        monitor_id=target.id,
        last_status=status,
        last_checked_at=now,
        last_alerted_at=last_alerted_at,
        last_alert_type=last_alert_type,
        last_content_hash=prev.last_content_hash,
        last_content_preview=prev.last_content_preview,
        last_price=current_price,
        etag=response.etag or prev.etag,
        last_modified=response.last_modified or prev.last_modified,
        consecutive_failures=0,
    )
    return EvaluationOutcome(result=result, next_state=next_state, alerts=alerts)


def _compute_change_percent(previous: Decimal | None, current: Decimal) -> float | None:
    if previous is None or previous == 0:
        return None
    return float(((current - previous) / previous) * Decimal(100))
