"""Tests for Console, File (JSONL), signed Webhook, and Composite notifiers."""

from __future__ import annotations

import json
from datetime import datetime
from pathlib import Path

import httpx
import pytest
from rich.console import Console

from pulsewatch.domain.exceptions import NotificationError
from pulsewatch.domain.models import AlertEvent, AlertSeverity, AlertType
from pulsewatch.infrastructure.config import (
    ConsoleNotifierConfig,
    FileNotifierConfig,
    WebhookFormat,
    WebhookNotifierConfig,
)
from pulsewatch.infrastructure.notifiers import (
    CompositeNotifier,
    ConsoleNotifier,
    FileNotifier,
    WebhookNotifier,
    build_notifiers,
    sign_payload,
)


def _sample_alert(now: datetime) -> AlertEvent:
    return AlertEvent(
        monitor_id="shop-watch",
        monitor_name="Shop Watch",
        url="https://shop.example.com/item",
        alert_type=AlertType.CONTENT_CHANGED,
        severity=AlertSeverity.WARNING,
        title="[CHANGED] Shop Watch",
        message="Product description changed.",
        triggered_at=now,
        metadata={"diff": "--- previous\n+++ current\n-old\n+new"},
    )


async def test_console_notifier_renders_panel_and_diff(fixed_now: datetime) -> None:
    console = Console(record=True, width=100)
    notifier = ConsoleNotifier(name="cli", console=console)
    await notifier.send(_sample_alert(fixed_now))

    rendered = console.export_text()
    assert "[CHANGED] Shop Watch" in rendered
    assert "Product description changed." in rendered
    assert "+new" in rendered


async def test_file_notifier_appends_jsonl_records(tmp_path: Path, fixed_now: datetime) -> None:
    log_path = tmp_path / "logs" / "alerts.jsonl"
    notifier = FileNotifier(log_path, name="audit")
    alert = _sample_alert(fixed_now)
    await notifier.send(alert)
    await notifier.send(alert)

    lines = log_path.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 2
    parsed = json.loads(lines[0])
    assert parsed["monitor_id"] == "shop-watch"
    assert parsed["alert_type"] == "content_changed"


@pytest.mark.parametrize(
    ("fmt", "expected_key"),
    [
        (WebhookFormat.GENERIC, "event"),
        (WebhookFormat.SLACK, "text"),
        (WebhookFormat.DISCORD, "embeds"),
    ],
)
async def test_webhook_notifier_formats_and_signs_payloads(
    fixed_now: datetime,
    fmt: WebhookFormat,
    expected_key: str,
) -> None:
    captured_body: bytes = b""
    captured_sig: str = ""

    def _handler(request: httpx.Request) -> httpx.Response:
        nonlocal captured_body, captured_sig
        captured_body = request.content
        captured_sig = request.headers.get("X-PulseWatch-Signature", "")
        return httpx.Response(200, text="ok")

    transport = httpx.MockTransport(_handler)
    async with httpx.AsyncClient(transport=transport) as client:
        notifier = WebhookNotifier(
            name="ops-hook",
            url="https://hooks.example.com/notify",
            payload_format=fmt,
            secret="my-hmac-secret",
            client=client,
        )
        await notifier.send(_sample_alert(fixed_now))

    assert captured_sig == sign_payload(captured_body, "my-hmac-secret")
    decoded = json.loads(captured_body.decode("utf-8"))
    assert expected_key in decoded


async def test_webhook_notifier_raises_on_http_error(fixed_now: datetime) -> None:
    transport = httpx.MockTransport(lambda _req: httpx.Response(500, text="err"))
    async with httpx.AsyncClient(transport=transport) as client:
        notifier = WebhookNotifier(
            name="broken-hook",
            url="https://hooks.example.com/fail",
            client=client,
        )
        with pytest.raises(NotificationError, match="HTTP 500"):
            await notifier.send(_sample_alert(fixed_now))


async def test_composite_notifier_isolates_failures_and_factory_filters_disabled(
    tmp_path: Path,
    fixed_now: datetime,
) -> None:
    received: list[str] = []

    class _FailingNotifier:
        @property
        def name(self) -> str:
            return "failing"

        async def send(self, alert: AlertEvent) -> None:
            raise NotificationError("boom")

    class _SpyNotifier:
        @property
        def name(self) -> str:
            return "spy"

        async def send(self, alert: AlertEvent) -> None:
            received.append(alert.title)

    composite = CompositeNotifier([_FailingNotifier(), _SpyNotifier()])
    await composite.send(_sample_alert(fixed_now))
    assert received == ["[CHANGED] Shop Watch"]

    built = build_notifiers(
        [
            ConsoleNotifierConfig(name="c1", enabled=True),
            FileNotifierConfig(name="f1", enabled=False, path=tmp_path / "a.jsonl"),
            WebhookNotifierConfig(name="w1", enabled=True, url="https://example.com/hook"),
        ]
    )
    assert [n.name for n in built] == ["c1", "w1"]
