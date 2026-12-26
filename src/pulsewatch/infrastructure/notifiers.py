"""Pluggable alert notifier adapters: Console (Rich), JSONL File, and signed Webhooks."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import json
import logging
from collections.abc import Sequence
from pathlib import Path

import httpx
from rich.console import Console
from rich.panel import Panel
from rich.text import Text

from pulsewatch.domain.exceptions import NotificationError
from pulsewatch.domain.models import AlertEvent, AlertSeverity
from pulsewatch.infrastructure.config import (
    ConsoleNotifierConfig,
    FileNotifierConfig,
    NotifierConfig,
    WebhookFormat,
    WebhookNotifierConfig,
)
from pulsewatch.ports.notifier import Notifier

logger = logging.getLogger(__name__)

_SEVERITY_STYLES: dict[AlertSeverity, str] = {
    AlertSeverity.INFO: "cyan",
    AlertSeverity.WARNING: "yellow",
    AlertSeverity.CRITICAL: "bold red",
}

_DISCORD_COLORS: dict[AlertSeverity, int] = {
    AlertSeverity.INFO: 0x0EA5E9,
    AlertSeverity.WARNING: 0xF59E0B,
    AlertSeverity.CRITICAL: 0xEF4444,
}


def sign_payload(body: bytes, secret: str) -> str:
    """Compute an HMAC-SHA256 webhook signature header value."""
    digest = hmac.new(secret.encode("utf-8"), body, hashlib.sha256).hexdigest()
    return f"sha256={digest}"


class ConsoleNotifier:
    """Renders structured Rich alert panels to the terminal."""

    def __init__(self, *, name: str = "console", console: Console | None = None) -> None:
        self._name = name
        self._console = console or Console()

    @property
    def name(self) -> str:
        return self._name

    async def send(self, alert: AlertEvent) -> None:
        style = _SEVERITY_STYLES[alert.severity]
        body = Text()
        body.append(f"{alert.message}\n", style="white")
        body.append(f"URL: {alert.url}\n", style="dim")
        body.append(f"Time: {alert.triggered_at.isoformat()}", style="dim")

        diff_text = alert.metadata.get("diff")
        if isinstance(diff_text, str) and diff_text:
            body.append(f"\n\n{diff_text}", style="bright_black")

        panel = Panel(
            body,
            title=alert.title,
            border_style=style,
            expand=False,
        )
        self._console.print(panel)


class FileNotifier:
    """Appends alerts as structured UTF-8 JSON Lines (JSONL) records."""

    def __init__(self, path: Path, *, name: str = "file") -> None:
        self._name = name
        self._path = path
        self._lock = asyncio.Lock()

    @property
    def name(self) -> str:
        return self._name

    async def send(self, alert: AlertEvent) -> None:
        record = {
            "monitor_id": alert.monitor_id,
            "monitor_name": alert.monitor_name,
            "url": alert.url,
            "alert_type": alert.alert_type.value,
            "severity": alert.severity.value,
            "title": alert.title,
            "message": alert.message,
            "triggered_at": alert.triggered_at.isoformat(),
            "metadata": dict(alert.metadata),
        }
        line = json.dumps(record, ensure_ascii=False) + "\n"

        async with self._lock:
            try:
                await asyncio.to_thread(self._append_line, line)
            except OSError as exc:
                raise NotificationError(f"Failed to write alert to '{self._path}': {exc}") from exc

    def _append_line(self, line: str) -> None:
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._path.open("a", encoding="utf-8") as fp:
            fp.write(line)


class WebhookNotifier:
    """Delivers JSON alerts over HTTP POST with optional HMAC-SHA256 signing."""

    def __init__(
        self,
        *,
        name: str,
        url: str,
        payload_format: WebhookFormat = WebhookFormat.GENERIC,
        secret: str | None = None,
        timeout_seconds: float = 10.0,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        self._name = name
        self._url = url
        self._payload_format = payload_format
        self._secret = secret
        self._timeout_seconds = timeout_seconds
        self._external_client = client

    @property
    def name(self) -> str:
        return self._name

    def _build_payload(self, alert: AlertEvent) -> dict[str, object]:
        if self._payload_format is WebhookFormat.SLACK:
            return {
                "text": f"*{alert.title}*\n{alert.message}\n<{alert.url}|Open target>",
            }
        if self._payload_format is WebhookFormat.DISCORD:
            return {
                "embeds": [
                    {
                        "title": alert.title,
                        "description": alert.message,
                        "url": alert.url,
                        "color": _DISCORD_COLORS[alert.severity],
                        "timestamp": alert.triggered_at.isoformat(),
                    }
                ]
            }
        return {
            "event": alert.alert_type.value,
            "severity": alert.severity.value,
            "monitor_id": alert.monitor_id,
            "monitor_name": alert.monitor_name,
            "url": alert.url,
            "title": alert.title,
            "message": alert.message,
            "triggered_at": alert.triggered_at.isoformat(),
            "metadata": dict(alert.metadata),
        }

    async def send(self, alert: AlertEvent) -> None:
        payload = self._build_payload(alert)
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
        headers = {
            "Content-Type": "application/json",
            "X-PulseWatch-Event": alert.alert_type.value,
        }
        if self._secret:
            headers["X-PulseWatch-Signature"] = sign_payload(body, self._secret)

        try:
            if self._external_client is not None:
                response = await self._external_client.post(
                    self._url,
                    content=body,
                    headers=headers,
                    timeout=self._timeout_seconds,
                )
            else:
                async with httpx.AsyncClient() as client:
                    response = await client.post(
                        self._url,
                        content=body,
                        headers=headers,
                        timeout=self._timeout_seconds,
                    )
        except httpx.HTTPError as exc:
            raise NotificationError(f"Webhook '{self._name}' request failed: {exc}") from exc

        if response.status_code >= 400:
            raise NotificationError(f"Webhook '{self._name}' returned HTTP {response.status_code}")


class CompositeNotifier:
    """Fans out alerts across multiple notifiers with fault isolation."""

    def __init__(self, notifiers: Sequence[Notifier], *, name: str = "composite") -> None:
        self._name = name
        self._notifiers = list(notifiers)

    @property
    def name(self) -> str:
        return self._name

    @property
    def notifiers(self) -> tuple[Notifier, ...]:
        return tuple(self._notifiers)

    async def send(self, alert: AlertEvent) -> None:
        if not self._notifiers:
            return
        results = await asyncio.gather(
            *(notifier.send(alert) for notifier in self._notifiers),
            return_exceptions=True,
        )
        for notifier, outcome in zip(self._notifiers, results, strict=True):
            if isinstance(outcome, BaseException):
                logger.error(
                    "Notifier '%s' failed for alert '%s': %s",
                    notifier.name,
                    alert.title,
                    outcome,
                )


def build_notifiers(
    configs: Sequence[NotifierConfig],
    *,
    console: Console | None = None,
    http_client: httpx.AsyncClient | None = None,
) -> list[Notifier]:
    """Instantiate enabled Notifier adapters from validated configuration."""
    instances: list[Notifier] = []
    for cfg in configs:
        if not cfg.enabled:
            continue
        if isinstance(cfg, ConsoleNotifierConfig):
            instances.append(ConsoleNotifier(name=cfg.name, console=console))
        elif isinstance(cfg, FileNotifierConfig):
            instances.append(FileNotifier(path=cfg.path, name=cfg.name))
        elif isinstance(cfg, WebhookNotifierConfig):
            instances.append(
                WebhookNotifier(
                    name=cfg.name,
                    url=cfg.url,
                    payload_format=cfg.format,
                    secret=cfg.secret,
                    timeout_seconds=cfg.timeout_seconds,
                    client=http_client,
                )
            )
    return instances
