"""Pure domain layer for PulseWatch."""

from pulsewatch.domain.evaluator import evaluate_check
from pulsewatch.domain.exceptions import (
    ConfigError,
    ExtractionError,
    FetchError,
    NotificationError,
    PulseWatchError,
    RepositoryError,
)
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
    MonitorSummary,
    MonitorTarget,
)
from pulsewatch.domain.parsers import (
    build_unified_diff,
    compute_content_hash,
    extract_content,
    extract_from_html,
    extract_from_json,
    parse_price,
)

__all__ = [
    "AlertEvent",
    "AlertSeverity",
    "AlertType",
    "CheckResult",
    "CheckStatus",
    "ConfigError",
    "EvaluationOutcome",
    "ExtractionError",
    "FetchError",
    "HttpResponse",
    "MonitorKind",
    "MonitorState",
    "MonitorSummary",
    "MonitorTarget",
    "NotificationError",
    "PulseWatchError",
    "RepositoryError",
    "build_unified_diff",
    "compute_content_hash",
    "evaluate_check",
    "extract_content",
    "extract_from_html",
    "extract_from_json",
    "parse_price",
]
