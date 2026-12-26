"""Async SQLite repository adapter using aiosqlite in WAL mode."""

from __future__ import annotations

import json
import math
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from types import TracebackType

import aiosqlite

from pulsewatch.domain.exceptions import RepositoryError
from pulsewatch.domain.models import (
    AlertEvent,
    AlertSeverity,
    AlertType,
    CheckResult,
    CheckStatus,
    EvaluationOutcome,
    MetadataValue,
    MonitorKind,
    MonitorState,
    MonitorSummary,
)

_SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS monitor_state (
    monitor_id TEXT PRIMARY KEY,
    monitor_name TEXT NOT NULL,
    kind TEXT NOT NULL,
    last_status TEXT,
    last_checked_at TEXT,
    last_alerted_at TEXT,
    last_alert_type TEXT,
    last_content_hash TEXT,
    last_content_preview TEXT,
    last_price TEXT,
    etag TEXT,
    last_modified TEXT,
    consecutive_failures INTEGER NOT NULL DEFAULT 0
);

CREATE TABLE IF NOT EXISTS check_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    monitor_id TEXT NOT NULL,
    monitor_name TEXT NOT NULL,
    kind TEXT NOT NULL,
    url TEXT NOT NULL,
    status TEXT NOT NULL,
    checked_at TEXT NOT NULL,
    http_status INTEGER,
    latency_ms REAL,
    content_hash TEXT,
    extracted_value TEXT,
    price TEXT,
    diff TEXT,
    error TEXT,
    not_modified INTEGER NOT NULL DEFAULT 0
);

CREATE INDEX IF NOT EXISTS idx_check_results_monitor_time
    ON check_results (monitor_id, checked_at DESC, id DESC);

CREATE TABLE IF NOT EXISTS alert_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    monitor_id TEXT NOT NULL,
    monitor_name TEXT NOT NULL,
    url TEXT NOT NULL,
    alert_type TEXT NOT NULL,
    severity TEXT NOT NULL,
    title TEXT NOT NULL,
    message TEXT NOT NULL,
    triggered_at TEXT NOT NULL,
    metadata_json TEXT NOT NULL DEFAULT '{}'
);

CREATE INDEX IF NOT EXISTS idx_alert_events_monitor_time
    ON alert_events (monitor_id, triggered_at DESC, id DESC);
"""


def _serialize_dt(value: datetime | None) -> str | None:
    if value is None:
        return None
    return value.astimezone(UTC).isoformat()


def _parse_dt(value: object) -> datetime | None:
    if not isinstance(value, str) or not value:
        return None
    parsed = datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        return parsed.replace(tzinfo=UTC)
    return parsed.astimezone(UTC)


def _parse_decimal(value: object) -> Decimal | None:
    if not isinstance(value, str) or not value:
        return None
    return Decimal(value)


def _compute_p95(values: list[float]) -> float | None:
    if not values:
        return None
    ordered = sorted(values)
    index = max(0, math.ceil(0.95 * len(ordered)) - 1)
    return ordered[index]


class SqliteMonitorRepository:
    """SQLite persistence adapter implementing MonitorRepository."""

    def __init__(self, db_path: Path) -> None:
        self._db_path = db_path
        self._conn: aiosqlite.Connection | None = None

    async def __aenter__(self) -> SqliteMonitorRepository:
        await self.initialize()
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        await self.close()

    async def initialize(self) -> None:
        """Open the SQLite database connection, apply pragmas, and ensure tables exist."""
        if self._conn is not None:
            return
        try:
            if str(self._db_path) != ":memory:":
                self._db_path.parent.mkdir(parents=True, exist_ok=True)
            conn = await aiosqlite.connect(self._db_path)
            conn.row_factory = aiosqlite.Row
            await conn.execute("PRAGMA journal_mode=WAL;")
            await conn.execute("PRAGMA foreign_keys=ON;")
            await conn.execute("PRAGMA busy_timeout=5000;")
            await conn.executescript(_SCHEMA_SQL)
            await conn.commit()
            self._conn = conn
        except aiosqlite.Error as exc:
            raise RepositoryError(f"Failed to initialize SQLite database: {exc}") from exc

    async def close(self) -> None:
        """Close the database connection."""
        if self._conn is not None:
            await self._conn.close()
            self._conn = None

    def _require_conn(self) -> aiosqlite.Connection:
        if self._conn is None:
            raise RepositoryError("Repository is not initialized. Call initialize() first.")
        return self._conn

    async def get_state(self, monitor_id: str) -> MonitorState | None:
        """Load latest state snapshot for a monitor."""
        conn = self._require_conn()
        try:
            async with conn.execute(
                """
                SELECT monitor_id, last_status, last_checked_at, last_alerted_at,
                       last_alert_type, last_content_hash, last_content_preview,
                       last_price, etag, last_modified, consecutive_failures
                FROM monitor_state
                WHERE monitor_id = ?
                """,
                (monitor_id,),
            ) as cursor:
                row = await cursor.fetchone()
        except aiosqlite.Error as exc:
            raise RepositoryError(f"Failed to load state for '{monitor_id}': {exc}") from exc

        if row is None:
            return None

        last_status_raw = row["last_status"]
        last_alert_raw = row["last_alert_type"]
        return MonitorState(
            monitor_id=str(row["monitor_id"]),
            last_status=CheckStatus(last_status_raw) if last_status_raw else None,
            last_checked_at=_parse_dt(row["last_checked_at"]),
            last_alerted_at=_parse_dt(row["last_alerted_at"]),
            last_alert_type=AlertType(last_alert_raw) if last_alert_raw else None,
            last_content_hash=row["last_content_hash"],
            last_content_preview=row["last_content_preview"],
            last_price=_parse_decimal(row["last_price"]),
            etag=row["etag"],
            last_modified=row["last_modified"],
            consecutive_failures=int(row["consecutive_failures"]),
        )

    async def save_outcome(self, outcome: EvaluationOutcome) -> None:
        """Persist check result, state snapshot, and alerts atomically."""
        conn = self._require_conn()
        res = outcome.result
        state = outcome.next_state

        try:
            await conn.execute(
                """
                INSERT INTO check_results (
                    monitor_id, monitor_name, kind, url, status, checked_at,
                    http_status, latency_ms, content_hash, extracted_value,
                    price, diff, error, not_modified
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    res.monitor_id,
                    res.monitor_name,
                    res.kind.value,
                    res.url,
                    res.status.value,
                    _serialize_dt(res.checked_at),
                    res.http_status,
                    res.latency_ms,
                    res.content_hash,
                    res.extracted_value,
                    str(res.price) if res.price is not None else None,
                    res.diff,
                    res.error,
                    int(res.not_modified),
                ),
            )

            await conn.execute(
                """
                INSERT INTO monitor_state (
                    monitor_id, monitor_name, kind, last_status, last_checked_at,
                    last_alerted_at, last_alert_type, last_content_hash,
                    last_content_preview, last_price, etag, last_modified,
                    consecutive_failures
                ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(monitor_id) DO UPDATE SET
                    monitor_name = excluded.monitor_name,
                    kind = excluded.kind,
                    last_status = excluded.last_status,
                    last_checked_at = excluded.last_checked_at,
                    last_alerted_at = excluded.last_alerted_at,
                    last_alert_type = excluded.last_alert_type,
                    last_content_hash = excluded.last_content_hash,
                    last_content_preview = excluded.last_content_preview,
                    last_price = excluded.last_price,
                    etag = excluded.etag,
                    last_modified = excluded.last_modified,
                    consecutive_failures = excluded.consecutive_failures
                """,
                (
                    state.monitor_id,
                    res.monitor_name,
                    res.kind.value,
                    state.last_status.value if state.last_status is not None else None,
                    _serialize_dt(state.last_checked_at),
                    _serialize_dt(state.last_alerted_at),
                    state.last_alert_type.value if state.last_alert_type is not None else None,
                    state.last_content_hash,
                    state.last_content_preview,
                    str(state.last_price) if state.last_price is not None else None,
                    state.etag,
                    state.last_modified,
                    state.consecutive_failures,
                ),
            )

            for alert in outcome.alerts:
                await conn.execute(
                    """
                    INSERT INTO alert_events (
                        monitor_id, monitor_name, url, alert_type, severity,
                        title, message, triggered_at, metadata_json
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                    """,
                    (
                        alert.monitor_id,
                        alert.monitor_name,
                        alert.url,
                        alert.alert_type.value,
                        alert.severity.value,
                        alert.title,
                        alert.message,
                        _serialize_dt(alert.triggered_at),
                        json.dumps(dict(alert.metadata), ensure_ascii=False),
                    ),
                )

            await conn.commit()
        except aiosqlite.Error as exc:
            await conn.rollback()
            raise RepositoryError(f"Failed to save outcome for '{res.monitor_id}': {exc}") from exc

    async def get_history(self, monitor_id: str, *, limit: int = 20) -> list[CheckResult]:
        """Return recent check results for a monitor ordered newest first."""
        conn = self._require_conn()
        try:
            async with conn.execute(
                """
                SELECT monitor_id, monitor_name, kind, url, status, checked_at,
                       http_status, latency_ms, content_hash, extracted_value,
                       price, diff, error, not_modified
                FROM check_results
                WHERE monitor_id = ?
                ORDER BY checked_at DESC, id DESC
                LIMIT ?
                """,
                (monitor_id, limit),
            ) as cursor:
                rows = await cursor.fetchall()
        except aiosqlite.Error as exc:
            raise RepositoryError(f"Failed to query history for '{monitor_id}': {exc}") from exc

        results: list[CheckResult] = []
        for row in rows:
            checked_at = _parse_dt(row["checked_at"])
            if checked_at is None:
                continue
            results.append(
                CheckResult(
                    monitor_id=str(row["monitor_id"]),
                    monitor_name=str(row["monitor_name"]),
                    kind=MonitorKind(row["kind"]),
                    url=str(row["url"]),
                    status=CheckStatus(row["status"]),
                    checked_at=checked_at,
                    http_status=row["http_status"],
                    latency_ms=row["latency_ms"],
                    content_hash=row["content_hash"],
                    extracted_value=row["extracted_value"],
                    price=_parse_decimal(row["price"]),
                    diff=row["diff"],
                    error=row["error"],
                    not_modified=bool(row["not_modified"]),
                )
            )
        return results

    async def get_recent_alerts(
        self,
        *,
        monitor_id: str | None = None,
        limit: int = 20,
    ) -> list[AlertEvent]:
        """Return recent alerts ordered newest first."""
        conn = self._require_conn()
        try:
            if monitor_id is not None:
                query = """
                    SELECT monitor_id, monitor_name, url, alert_type, severity,
                           title, message, triggered_at, metadata_json
                    FROM alert_events
                    WHERE monitor_id = ?
                    ORDER BY triggered_at DESC, id DESC
                    LIMIT ?
                """
                params: tuple[object, ...] = (monitor_id, limit)
            else:
                query = """
                    SELECT monitor_id, monitor_name, url, alert_type, severity,
                           title, message, triggered_at, metadata_json
                    FROM alert_events
                    ORDER BY triggered_at DESC, id DESC
                    LIMIT ?
                """
                params = (limit,)

            async with conn.execute(query, params) as cursor:
                rows = await cursor.fetchall()
        except aiosqlite.Error as exc:
            raise RepositoryError(f"Failed to query alerts: {exc}") from exc

        alerts: list[AlertEvent] = []
        for row in rows:
            triggered_at = _parse_dt(row["triggered_at"])
            if triggered_at is None:
                continue
            raw_meta = json.loads(row["metadata_json"] or "{}")
            metadata: dict[str, MetadataValue] = (
                {str(k): v for k, v in raw_meta.items()} if isinstance(raw_meta, dict) else {}
            )
            alerts.append(
                AlertEvent(
                    monitor_id=str(row["monitor_id"]),
                    monitor_name=str(row["monitor_name"]),
                    url=str(row["url"]),
                    alert_type=AlertType(row["alert_type"]),
                    severity=AlertSeverity(row["severity"]),
                    title=str(row["title"]),
                    message=str(row["message"]),
                    triggered_at=triggered_at,
                    metadata=metadata,
                )
            )
        return alerts

    async def get_summaries(
        self,
        *,
        monitor_id: str | None = None,
    ) -> list[MonitorSummary]:
        """Aggregate check history, latency percentiles, prices, and alert counts."""
        conn = self._require_conn()
        try:
            if monitor_id is not None:
                state_query = """
                    SELECT monitor_id, monitor_name, kind, last_status,
                           last_checked_at, last_price
                    FROM monitor_state
                    WHERE monitor_id = ?
                    ORDER BY monitor_id ASC
                """
                state_params: tuple[object, ...] = (monitor_id,)
            else:
                state_query = """
                    SELECT monitor_id, monitor_name, kind, last_status,
                           last_checked_at, last_price
                    FROM monitor_state
                    ORDER BY monitor_id ASC
                """
                state_params = ()

            async with conn.execute(state_query, state_params) as cursor:
                state_rows = await cursor.fetchall()

            summaries: list[MonitorSummary] = []
            for s_row in state_rows:
                mid = str(s_row["monitor_id"])

                async with conn.execute(
                    """
                    SELECT status, latency_ms, price
                    FROM check_results
                    WHERE monitor_id = ?
                    """,
                    (mid,),
                ) as check_cursor:
                    check_rows = list(await check_cursor.fetchall())

                async with conn.execute(
                    "SELECT COUNT(*) AS cnt FROM alert_events WHERE monitor_id = ?",
                    (mid,),
                ) as alert_cursor:
                    alert_row = await alert_cursor.fetchone()
                    total_alerts = int(alert_row["cnt"]) if alert_row is not None else 0

                total_checks = len(check_rows)
                successful_checks = sum(
                    1 for c in check_rows if str(c["status"]) != CheckStatus.DOWN.value
                )
                uptime_percent = (
                    (successful_checks / total_checks) * 100.0 if total_checks > 0 else 0.0
                )
                latencies = [
                    float(c["latency_ms"]) for c in check_rows if c["latency_ms"] is not None
                ]
                avg_latency = (sum(latencies) / len(latencies)) if latencies else None
                p95_latency = _compute_p95(latencies)

                prices = [Decimal(str(c["price"])) for c in check_rows if c["price"] is not None]
                min_price = min(prices) if prices else None
                max_price = max(prices) if prices else None

                last_status_raw = s_row["last_status"]
                summaries.append(
                    MonitorSummary(
                        monitor_id=mid,
                        monitor_name=str(s_row["monitor_name"]),
                        kind=MonitorKind(s_row["kind"]),
                        total_checks=total_checks,
                        successful_checks=successful_checks,
                        uptime_percent=round(uptime_percent, 2),
                        avg_latency_ms=round(avg_latency, 2) if avg_latency is not None else None,
                        p95_latency_ms=round(p95_latency, 2) if p95_latency is not None else None,
                        last_status=CheckStatus(last_status_raw) if last_status_raw else None,
                        last_checked_at=_parse_dt(s_row["last_checked_at"]),
                        last_price=_parse_decimal(s_row["last_price"]),
                        min_price=min_price,
                        max_price=max_price,
                        total_alerts=total_alerts,
                    )
                )
            return summaries
        except aiosqlite.Error as exc:
            raise RepositoryError(f"Failed to compute monitor summaries: {exc}") from exc
