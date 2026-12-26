"""PulseWatch command-line interface."""

from __future__ import annotations

import asyncio
import contextlib
import json
import signal
from pathlib import Path
from typing import Annotated

import typer
from rich.console import Console
from rich.table import Table

from pulsewatch import __version__
from pulsewatch.application.reporting import ReportingService, StatusSnapshot
from pulsewatch.application.runner import MonitorRunner
from pulsewatch.application.scheduler import AsyncScheduler
from pulsewatch.domain.exceptions import ConfigError, PulseWatchError
from pulsewatch.domain.models import (
    AlertSeverity,
    CheckResult,
    CheckStatus,
    EvaluationOutcome,
    MonitorTarget,
)
from pulsewatch.infrastructure.config import AppConfig, load_config
from pulsewatch.infrastructure.http_fetcher import HttpxFetcher
from pulsewatch.infrastructure.logging import configure_logging
from pulsewatch.infrastructure.notifiers import CompositeNotifier, build_notifiers
from pulsewatch.infrastructure.sqlite_repository import SqliteMonitorRepository

app = typer.Typer(
    name="pulsewatch",
    help="Asynchronous web monitoring, change detection, and alerting service.",
    no_args_is_help=True,
    add_completion=False,
)

_STATUS_STYLES: dict[CheckStatus, str] = {
    CheckStatus.UP: "bold green",
    CheckStatus.NOT_MODIFIED: "green",
    CheckStatus.CHANGED: "bold cyan",
    CheckStatus.DEGRADED: "bold yellow",
    CheckStatus.DOWN: "bold red",
}

_ALERT_STYLES: dict[AlertSeverity, str] = {
    AlertSeverity.INFO: "cyan",
    AlertSeverity.WARNING: "yellow",
    AlertSeverity.CRITICAL: "bold red",
}

_STARTER_CONFIG = """# PulseWatch Monitor Configuration
settings:
  db_path: data/pulsewatch.db
  max_concurrency: 10
  default_timeout_seconds: 15.0
  default_retries: 2

notifiers:
  - name: terminal
    type: console
    enabled: true
  - name: audit-log
    type: file
    enabled: true
    path: data/alerts.jsonl

monitors:
  - id: python-org-uptime
    name: Python.org Availability
    url: https://www.python.org/
    kind: uptime
    interval_seconds: 60
    expected_status: 200
    max_latency_ms: 2000.0
    required_keyword: Python
    cooldown_seconds: 300
    tags: [production, web]

  - id: pypi-status-content
    name: PyPI Status Summary
    url: https://status.python.org/
    kind: content
    interval_seconds: 180
    selector: "h1"
    ignore_whitespace: true
    cooldown_seconds: 600
    tags: [status, content]
"""


def _format_status(status: CheckStatus | None) -> str:
    if status is None:
        return "[dim]-[/dim]"
    style = _STATUS_STYLES[status]
    return f"[{style}]{status.value.upper()}[/{style}]"


def _render_check_results(console: Console, outcomes: list[EvaluationOutcome]) -> None:
    table = Table(title="PulseWatch Check Results", header_style="bold magenta")
    table.add_column("Monitor", style="bold")
    table.add_column("Kind")
    table.add_column("Status")
    table.add_column("HTTP", justify="right")
    table.add_column("Latency", justify="right")
    table.add_column("Detail")

    for outcome in outcomes:
        res = outcome.result
        http_text = str(res.http_status) if res.http_status is not None else "-"
        latency_text = f"{res.latency_ms:.1f} ms" if res.latency_ms is not None else "-"
        if res.error:
            detail = f"[red]{res.error}[/red]"
        elif res.price is not None:
            detail = f"Price: {res.price}"
        elif res.not_modified:
            detail = "304 Not Modified"
        elif res.diff:
            detail = f"Content changed ({len(outcome.alerts)} alert)"
        elif res.content_hash:
            detail = f"sha256:{res.content_hash[:10]}"
        else:
            detail = "OK"

        table.add_row(
            res.monitor_id,
            res.kind.value,
            _format_status(res.status),
            http_text,
            latency_text,
            detail,
        )

    console.print(table)


def _render_status_snapshot(console: Console, snapshot: StatusSnapshot) -> None:
    if not snapshot.summaries:
        console.print("[yellow]No monitoring data recorded yet.[/yellow]")
        return

    summary_table = Table(
        title=(
            f"PulseWatch Status ({snapshot.healthy_monitors}/{snapshot.total_monitors} healthy)"
        ),
        header_style="bold magenta",
    )
    summary_table.add_column("Monitor", style="bold")
    summary_table.add_column("Kind")
    summary_table.add_column("Status")
    summary_table.add_column("Uptime", justify="right")
    summary_table.add_column("Checks", justify="right")
    summary_table.add_column("Avg / P95", justify="right")
    summary_table.add_column("Price (Last / Min-Max)", justify="right")
    summary_table.add_column("Alerts", justify="right")

    for item in snapshot.summaries:
        latency = (
            f"{item.avg_latency_ms:.0f} / {item.p95_latency_ms:.0f} ms"
            if item.avg_latency_ms is not None and item.p95_latency_ms is not None
            else "-"
        )
        price_col = (
            f"{item.last_price} ({item.min_price}-{item.max_price})"
            if item.last_price is not None
            else "-"
        )
        summary_table.add_row(
            item.monitor_id,
            item.kind.value,
            _format_status(item.last_status),
            f"{item.uptime_percent:.1f}%",
            f"{item.successful_checks}/{item.total_checks}",
            latency,
            price_col,
            str(item.total_alerts),
        )

    console.print(summary_table)

    if snapshot.recent_alerts:
        alert_table = Table(title="Recent Alerts", header_style="bold cyan")
        alert_table.add_column("Time")
        alert_table.add_column("Severity")
        alert_table.add_column("Monitor", style="bold")
        alert_table.add_column("Title")

        for alert in snapshot.recent_alerts:
            sev_style = _ALERT_STYLES[alert.severity]
            alert_table.add_row(
                alert.triggered_at.strftime("%Y-%m-%d %H:%M:%S UTC"),
                f"[{sev_style}]{alert.severity.value.upper()}[/{sev_style}]",
                alert.monitor_id,
                alert.title,
            )
        console.print(alert_table)


def _render_history(console: Console, monitor_id: str, history: list[CheckResult]) -> None:
    if not history:
        console.print(f"[yellow]No check history found for monitor '{monitor_id}'.[/yellow]")
        return

    table = Table(title=f"Check History: {monitor_id}", header_style="bold magenta")
    table.add_column("Timestamp")
    table.add_column("Status")
    table.add_column("HTTP", justify="right")
    table.add_column("Latency", justify="right")
    table.add_column("Price / Hash")
    table.add_column("Error")

    for row in history:
        value = (
            str(row.price)
            if row.price is not None
            else (row.content_hash[:12] if row.content_hash else "-")
        )
        table.add_row(
            row.checked_at.strftime("%Y-%m-%d %H:%M:%S UTC"),
            _format_status(row.status),
            str(row.http_status) if row.http_status is not None else "-",
            f"{row.latency_ms:.1f} ms" if row.latency_ms is not None else "-",
            value,
            row.error or "",
        )
    console.print(table)


def _load_or_exit(config_path: Path, console: Console) -> AppConfig:
    try:
        return load_config(config_path)
    except ConfigError as exc:
        console.print(f"[bold red]Configuration error:[/bold red] {exc}")
        raise typer.Exit(code=2) from exc


def _select_targets(
    config: AppConfig,
    *,
    tag: str | None,
    console: Console,
) -> list[MonitorTarget]:
    targets = config.enabled_targets(tag=tag)
    if not targets:
        filter_msg = f" matching tag '{tag}'" if tag else ""
        console.print(f"[yellow]No enabled monitors found{filter_msg}.[/yellow]")
    return targets


@app.command()
def version() -> None:
    """Display the installed PulseWatch version."""
    Console().print(f"PulseWatch {__version__}")


@app.command()
def init(
    output: Annotated[
        Path,
        typer.Option("--output", "-o", help="Path to write the starter configuration file."),
    ] = Path("monitors.yaml"),
    force: Annotated[
        bool,
        typer.Option("--force", "-f", help="Overwrite the output file if it already exists."),
    ] = False,
) -> None:
    """Generate a ready-to-use starter monitors.yaml configuration file."""
    console = Console()
    if output.exists() and not force:
        console.print(f"[red]File already exists:[/red] {output} (pass --force to overwrite)")
        raise typer.Exit(code=1)

    output.parent.mkdir(parents=True, exist_ok=True)
    output.write_text(_STARTER_CONFIG, encoding="utf-8")
    console.print(f"[green]Created starter configuration at[/green] {output}")


@app.command()
def validate(
    config: Annotated[
        Path,
        typer.Option("--config", "-c", help="Path to the YAML configuration file."),
    ] = Path("monitors.yaml"),
) -> None:
    """Validate a PulseWatch YAML configuration file."""
    console = Console()
    loaded = _load_or_exit(config, console)

    table = Table(title=f"Valid Configuration: {config}", header_style="bold green")
    table.add_column("Monitor ID", style="bold")
    table.add_column("Kind")
    table.add_column("Enabled")
    table.add_column("Interval")
    table.add_column("URL")

    for monitor in loaded.monitors:
        table.add_row(
            monitor.id,
            monitor.kind.value,
            "yes" if monitor.enabled else "no",
            f"{monitor.interval_seconds}s",
            monitor.url,
        )

    console.print(table)
    enabled_notifiers = [n.name for n in loaded.notifiers if n.enabled]
    console.print(
        f"[green]OK[/green] - {len(loaded.monitors)} monitor(s), "
        f"{len(enabled_notifiers)} enabled notifier(s): "
        f"{', '.join(enabled_notifiers) or 'none'}"
    )


@app.command()
def check(
    config: Annotated[
        Path,
        typer.Option("--config", "-c", help="Path to the YAML configuration file."),
    ] = Path("monitors.yaml"),
    tag: Annotated[
        str | None,
        typer.Option("--tag", "-t", help="Only run monitors carrying this tag."),
    ] = None,
    db: Annotated[
        Path | None,
        typer.Option("--db", help="Override SQLite database file path."),
    ] = None,
    no_notify: Annotated[
        bool,
        typer.Option("--no-notify", help="Suppress outbound alert notifications."),
    ] = False,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit machine-readable JSON results."),
    ] = False,
    fail_on_down: Annotated[
        bool,
        typer.Option("--fail-on-down", help="Exit with code 1 if any monitor is DOWN."),
    ] = False,
) -> None:
    """Run a single concurrent check pass across all enabled monitors."""
    console = Console()
    loaded = _load_or_exit(config, console)
    configure_logging(loaded.settings.log_level, loaded.settings.log_format)

    targets = _select_targets(loaded, tag=tag, console=console)
    if not targets:
        return

    db_path = db or loaded.settings.db_path

    async def _run() -> list[EvaluationOutcome]:
        notifier = (
            None
            if no_notify
            else CompositeNotifier(build_notifiers(loaded.notifiers, console=console))
        )
        async with (
            SqliteMonitorRepository(db_path) as repo,
            HttpxFetcher(user_agent=loaded.settings.user_agent) as fetcher,
        ):
            runner = MonitorRunner(
                fetcher=fetcher,
                repository=repo,
                notifier=notifier,
                max_concurrency=loaded.settings.max_concurrency,
            )
            return await runner.check_many(targets)

    try:
        outcomes = asyncio.run(_run())
    except PulseWatchError as exc:
        console.print(f"[bold red]Execution error:[/bold red] {exc}")
        raise typer.Exit(code=1) from exc

    if json_output:
        serialized = [
            {
                "monitor_id": o.result.monitor_id,
                "name": o.result.monitor_name,
                "kind": o.result.kind.value,
                "url": o.result.url,
                "status": o.result.status.value,
                "http_status": o.result.http_status,
                "latency_ms": round(o.result.latency_ms, 2)
                if o.result.latency_ms is not None
                else None,
                "price": str(o.result.price) if o.result.price is not None else None,
                "error": o.result.error,
                "alerts_emitted": len(o.alerts),
                "checked_at": o.result.checked_at.isoformat(),
            }
            for o in outcomes
        ]
        console.print_json(json.dumps(serialized, ensure_ascii=False))
    else:
        _render_check_results(console, outcomes)

    if fail_on_down and any(o.result.status is CheckStatus.DOWN for o in outcomes):
        raise typer.Exit(code=1)


@app.command()
def watch(
    config: Annotated[
        Path,
        typer.Option("--config", "-c", help="Path to the YAML configuration file."),
    ] = Path("monitors.yaml"),
    tag: Annotated[
        str | None,
        typer.Option("--tag", "-t", help="Only watch monitors carrying this tag."),
    ] = None,
    db: Annotated[
        Path | None,
        typer.Option("--db", help="Override SQLite database file path."),
    ] = None,
    max_cycles: Annotated[
        int | None,
        typer.Option("--max-cycles", min=1, help="Optional max check cycles per monitor."),
    ] = None,
) -> None:
    """Continuously monitor targets on their configured intervals."""
    console = Console()
    loaded = _load_or_exit(config, console)
    configure_logging(loaded.settings.log_level, loaded.settings.log_format)

    targets = _select_targets(loaded, tag=tag, console=console)
    if not targets:
        return

    db_path = db or loaded.settings.db_path
    console.print(
        f"[bold cyan]PulseWatch[/bold cyan] watching {len(targets)} monitor(s). "
        "Press Ctrl+C to stop gracefully."
    )

    def _on_outcome(outcome: EvaluationOutcome) -> None:
        res = outcome.result
        latency = f"{res.latency_ms:.0f}ms" if res.latency_ms is not None else "-"
        extra = f" price={res.price}" if res.price is not None else ""
        err = f" error={res.error}" if res.error else ""
        console.print(
            f"[dim]{res.checked_at.strftime('%H:%M:%S')}[/dim] "
            f"[bold]{res.monitor_id}[/bold] "
            f"{_format_status(res.status)} ({latency}){extra}{err}"
        )

    async def _run() -> None:
        stop_event = asyncio.Event()
        loop = asyncio.get_running_loop()

        def _handle_stop() -> None:
            stop_event.set()

        for sig in (signal.SIGINT, signal.SIGTERM):
            # Windows event loops lack add_signal_handler; Ctrl+C falls back to KeyboardInterrupt.
            with contextlib.suppress(NotImplementedError):
                loop.add_signal_handler(sig, _handle_stop)

        notifier = CompositeNotifier(build_notifiers(loaded.notifiers, console=console))
        async with (
            SqliteMonitorRepository(db_path) as repo,
            HttpxFetcher(user_agent=loaded.settings.user_agent) as fetcher,
        ):
            runner = MonitorRunner(
                fetcher=fetcher,
                repository=repo,
                notifier=notifier,
                max_concurrency=loaded.settings.max_concurrency,
            )
            scheduler = AsyncScheduler(runner, on_outcome=_on_outcome)
            await scheduler.run(
                targets,
                stop_event=stop_event,
                max_cycles_per_target=max_cycles,
            )

    try:
        asyncio.run(_run())
    except KeyboardInterrupt:
        console.print("\n[yellow]PulseWatch stopped gracefully.[/yellow]")


@app.command()
def status(
    db: Annotated[
        Path,
        typer.Option("--db", help="Path to the PulseWatch SQLite database."),
    ] = Path("data/pulsewatch.db"),
    monitor: Annotated[
        str | None,
        typer.Option("--monitor", "-m", help="Filter status to a specific monitor ID."),
    ] = None,
    alerts: Annotated[
        int,
        typer.Option("--alerts", min=0, max=100, help="Number of recent alerts to show."),
    ] = 10,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit machine-readable JSON output."),
    ] = False,
) -> None:
    """Display aggregated uptime, latency percentiles, price ranges, and recent alerts."""
    console = Console()
    if not db.exists():
        console.print(f"[yellow]Database not found:[/yellow] {db}")
        raise typer.Exit(code=1)

    async def _load() -> StatusSnapshot:
        async with SqliteMonitorRepository(db) as repo:
            service = ReportingService(repo)
            return await service.get_status_snapshot(monitor_id=monitor, alert_limit=alerts)

    snapshot = asyncio.run(_load())
    if json_output:
        payload = {
            "total_monitors": snapshot.total_monitors,
            "healthy_monitors": snapshot.healthy_monitors,
            "unhealthy_monitors": snapshot.unhealthy_monitors,
            "monitors": [
                {
                    "monitor_id": s.monitor_id,
                    "monitor_name": s.monitor_name,
                    "kind": s.kind.value,
                    "total_checks": s.total_checks,
                    "successful_checks": s.successful_checks,
                    "uptime_percent": s.uptime_percent,
                    "avg_latency_ms": s.avg_latency_ms,
                    "p95_latency_ms": s.p95_latency_ms,
                    "last_status": s.last_status.value if s.last_status else None,
                    "last_price": str(s.last_price) if s.last_price is not None else None,
                    "min_price": str(s.min_price) if s.min_price is not None else None,
                    "max_price": str(s.max_price) if s.max_price is not None else None,
                    "total_alerts": s.total_alerts,
                }
                for s in snapshot.summaries
            ],
            "recent_alerts": [
                {
                    "monitor_id": a.monitor_id,
                    "alert_type": a.alert_type.value,
                    "severity": a.severity.value,
                    "title": a.title,
                    "message": a.message,
                    "triggered_at": a.triggered_at.isoformat(),
                }
                for a in snapshot.recent_alerts
            ],
        }
        console.print_json(json.dumps(payload, ensure_ascii=False))
    else:
        _render_status_snapshot(console, snapshot)


@app.command()
def history(
    monitor_id: Annotated[str, typer.Argument(help="Monitor ID to inspect.")],
    db: Annotated[
        Path,
        typer.Option("--db", help="Path to the PulseWatch SQLite database."),
    ] = Path("data/pulsewatch.db"),
    limit: Annotated[
        int,
        typer.Option("--limit", "-n", min=1, max=200, help="Maximum history entries to show."),
    ] = 20,
    json_output: Annotated[
        bool,
        typer.Option("--json", help="Emit machine-readable JSON output."),
    ] = False,
) -> None:
    """Show chronological check history for a specific monitor."""
    console = Console()
    if not db.exists():
        console.print(f"[yellow]Database not found:[/yellow] {db}")
        raise typer.Exit(code=1)

    async def _load() -> list[CheckResult]:
        async with SqliteMonitorRepository(db) as repo:
            service = ReportingService(repo)
            return await service.get_history(monitor_id, limit=limit)

    rows = asyncio.run(_load())
    if json_output:
        payload = [
            {
                "monitor_id": r.monitor_id,
                "status": r.status.value,
                "http_status": r.http_status,
                "latency_ms": round(r.latency_ms, 2) if r.latency_ms is not None else None,
                "price": str(r.price) if r.price is not None else None,
                "content_hash": r.content_hash,
                "error": r.error,
                "checked_at": r.checked_at.isoformat(),
            }
            for r in rows
        ]
        console.print_json(json.dumps(payload, ensure_ascii=False))
    else:
        _render_history(console, monitor_id, rows)
