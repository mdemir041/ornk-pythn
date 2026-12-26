"""Core immutable domain models and enums for PulseWatch."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from decimal import Decimal
from enum import StrEnum

type MetadataValue = str | int | float | bool | None


class MonitorKind(StrEnum):
    """Supported web monitoring strategies."""

    UPTIME = "uptime"
    CONTENT = "content"
    PRICE = "price"


class CheckStatus(StrEnum):
    """Outcome status of a single monitor check."""

    UP = "up"
    DEGRADED = "degraded"
    DOWN = "down"
    CHANGED = "changed"
    NOT_MODIFIED = "not_modified"


class AlertSeverity(StrEnum):
    """Severity levels for emitted alerts."""

    INFO = "info"
    WARNING = "warning"
    CRITICAL = "critical"


class AlertType(StrEnum):
    """Categorized alert event types."""

    DOWN = "down"
    RECOVERED = "recovered"
    LATENCY_HIGH = "latency_high"
    CONTENT_CHANGED = "content_changed"
    PRICE_TARGET_MET = "price_target_met"
    PRICE_CHANGED = "price_changed"


@dataclass(slots=True, frozen=True)
class HttpResponse:
    """Normalized HTTP response returned by an HttpFetcher adapter."""

    url: str
    status_code: int
    body: str
    latency_ms: float
    headers: Mapping[str, str] = field(default_factory=dict)
    not_modified: bool = False
    etag: str | None = None
    last_modified: str | None = None


@dataclass(slots=True, frozen=True)
class MonitorTarget:
    """Configuration definition of a monitored target."""

    id: str
    name: str
    url: str
    kind: MonitorKind
    enabled: bool = True
    interval_seconds: int = 60
    timeout_seconds: float = 15.0
    retries: int = 2
    headers: Mapping[str, str] = field(default_factory=dict)
    expected_status: int = 200
    max_latency_ms: float | None = None
    required_keyword: str | None = None
    selector: str | None = None
    json_path: str | None = None
    ignore_whitespace: bool = True
    currency: str = "USD"
    target_price: Decimal | None = None
    min_change_percent: float | None = None
    cooldown_seconds: int = 300
    tags: tuple[str, ...] = ()


@dataclass(slots=True, frozen=True)
class MonitorState:
    """Latest persisted state snapshot for a monitor."""

    monitor_id: str
    last_status: CheckStatus | None = None
    last_checked_at: datetime | None = None
    last_alerted_at: datetime | None = None
    last_alert_type: AlertType | None = None
    last_content_hash: str | None = None
    last_content_preview: str | None = None
    last_price: Decimal | None = None
    etag: str | None = None
    last_modified: str | None = None
    consecutive_failures: int = 0


@dataclass(slots=True, frozen=True)
class CheckResult:
    """Immutable record representing a completed monitor check."""

    monitor_id: str
    monitor_name: str
    kind: MonitorKind
    url: str
    status: CheckStatus
    checked_at: datetime
    http_status: int | None = None
    latency_ms: float | None = None
    content_hash: str | None = None
    extracted_value: str | None = None
    price: Decimal | None = None
    diff: str | None = None
    error: str | None = None
    not_modified: bool = False


@dataclass(slots=True, frozen=True)
class AlertEvent:
    """Structured alert event dispatched to notifiers and recorded in storage."""

    monitor_id: str
    monitor_name: str
    url: str
    alert_type: AlertType
    severity: AlertSeverity
    title: str
    message: str
    triggered_at: datetime
    metadata: Mapping[str, MetadataValue] = field(default_factory=dict)


@dataclass(slots=True, frozen=True)
class EvaluationOutcome:
    """Combined output of evaluating a fetched response against monitor rules."""

    result: CheckResult
    next_state: MonitorState
    alerts: tuple[AlertEvent, ...] = ()


@dataclass(slots=True, frozen=True)
class MonitorSummary:
    """Aggregated analytics for a monitor across its check history."""

    monitor_id: str
    monitor_name: str
    kind: MonitorKind
    total_checks: int
    successful_checks: int
    uptime_percent: float
    avg_latency_ms: float | None
    p95_latency_ms: float | None
    last_status: CheckStatus | None
    last_checked_at: datetime | None
    last_price: Decimal | None
    min_price: Decimal | None
    max_price: Decimal | None
    total_alerts: int
