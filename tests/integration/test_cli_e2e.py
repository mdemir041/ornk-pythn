"""End-to-end CLI integration tests exercising a real local HTTP server and SQLite DB."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from typer.testing import CliRunner

from pulsewatch.cli.main import app
from tests.conftest import LocalHttpServer

runner = CliRunner()


@pytest.mark.integration
def test_cli_init_validate_and_version(tmp_path: Path) -> None:
    ver = runner.invoke(app, ["version"])
    assert ver.exit_code == 0
    assert "PulseWatch" in ver.output

    cfg_path = tmp_path / "monitors.yaml"
    init_res = runner.invoke(app, ["init", "--output", str(cfg_path)])
    assert init_res.exit_code == 0
    assert cfg_path.exists()

    # Refuses overwrite without --force
    dup_res = runner.invoke(app, ["init", "--output", str(cfg_path)])
    assert dup_res.exit_code == 1

    # Overwrites cleanly with --force
    force_res = runner.invoke(app, ["init", "--output", str(cfg_path), "--force"])
    assert force_res.exit_code == 0

    val_res = runner.invoke(app, ["validate", "--config", str(cfg_path)])
    assert val_res.exit_code == 0
    assert "OK" in val_res.output


@pytest.mark.integration
def test_cli_end_to_end_check_change_detection_watch_status_and_history(
    tmp_path: Path,
    local_http_server: LocalHttpServer,
) -> None:
    db_path = tmp_path / "e2e.db"
    alerts_path = tmp_path / "alerts.jsonl"
    cfg_path = tmp_path / "e2e.yaml"

    cfg_path.write_text(
        f"""
settings:
  db_path: {db_path.as_posix()}
  max_concurrency: 5
  default_timeout_seconds: 5.0
  default_retries: 1

notifiers:
  - name: console
    type: console
    enabled: true
  - name: audit
    type: file
    enabled: true
    path: {alerts_path.as_posix()}

monitors:
  - id: local-health
    name: Local Health
    url: {local_http_server.base_url}/health
    kind: uptime
    interval_seconds: 5
    expected_status: 200
    required_keyword: PulseWatch OK
    cooldown_seconds: 0
    tags: [core]

  - id: local-news
    name: Local News
    url: {local_http_server.base_url}/news
    kind: content
    interval_seconds: 5
    selector: ".headline"
    cooldown_seconds: 0
    tags: [content]

  - id: local-price
    name: Local Product Price
    url: {local_http_server.base_url}/api/product
    kind: price
    interval_seconds: 5
    json_path: product.price
    currency: TRY
    target_price: "1200.00"
    cooldown_seconds: 0
    tags: [pricing]
""",
        encoding="utf-8",
    )

    # Pass 1: Baseline (all UP, no alerts yet)
    first = runner.invoke(app, ["check", "--config", str(cfg_path), "--json"])
    assert first.exit_code == 0, first.output
    first_data = json.loads(first.output)
    assert len(first_data) == 3
    assert all(item["status"] == "up" for item in first_data)

    # Pass 2: ETag 304 on /news, price drops below target, /health goes DOWN
    local_http_server.state.uptime_status = 500
    local_http_server.state.price_amount = "1099.50"
    second = runner.invoke(
        app,
        ["check", "--config", str(cfg_path), "--fail-on-down"],
    )
    assert second.exit_code == 1

    # Verify JSONL audit log received both DOWN and PRICE_TARGET_MET alerts
    alert_records = [
        json.loads(line) for line in alerts_path.read_text(encoding="utf-8").splitlines()
    ]
    alert_types = {rec["alert_type"] for rec in alert_records}
    assert "down" in alert_types
    assert "price_target_met" in alert_types

    # Pass 3: Recover /health and update /news content with a new ETag via watch --max-cycles 1
    local_http_server.state.uptime_status = 200
    local_http_server.state.etag = '"v2-etag"'
    local_http_server.state.content_html = (
        "<html><body><main><h1 class='headline'>Release v2.0</h1></main></body></html>"
    )
    watch_res = runner.invoke(app, ["watch", "--config", str(cfg_path), "--max-cycles", "1"])
    assert watch_res.exit_code == 0, watch_res.output

    # Inspect status --json
    status_res = runner.invoke(app, ["status", "--db", str(db_path), "--json"])
    assert status_res.exit_code == 0, status_res.output
    status_data = json.loads(status_res.output)
    assert status_data["total_monitors"] == 3
    assert status_data["healthy_monitors"] == 3

    by_id = {m["monitor_id"]: m for m in status_data["monitors"]}
    assert by_id["local-price"]["min_price"] == "1099.50"
    assert by_id["local-price"]["max_price"] == "1499.90"
    assert by_id["local-news"]["last_status"] == "changed"

    # Inspect rich table output for status and history as well as JSON modes
    status_rich = runner.invoke(app, ["status", "--db", str(db_path)])
    assert status_rich.exit_code == 0, status_rich.output
    assert "PulseWatch Status" in status_rich.output
    assert "Recent Alerts" in status_rich.output

    hist_rich = runner.invoke(app, ["history", "local-health", "--db", str(db_path)])
    assert hist_rich.exit_code == 0, hist_rich.output
    assert "Check History: local-health" in hist_rich.output

    # Missing database returns exit code 1 cleanly
    missing_db = runner.invoke(app, ["status", "--db", str(tmp_path / "missing.db")])
    assert missing_db.exit_code == 1

    # Invalid config returns exit code 2 cleanly
    bad_cfg = tmp_path / "bad.yaml"
    bad_cfg.write_text("monitors: []\n", encoding="utf-8")
    bad_val = runner.invoke(app, ["validate", "--config", str(bad_cfg)])
    assert bad_val.exit_code == 2

    # Inspect history --json
    hist_res = runner.invoke(
        app,
        ["history", "local-health", "--db", str(db_path), "--limit", "5", "--json"],
    )
    assert hist_res.exit_code == 0, hist_res.output
    hist_data = json.loads(hist_res.output)
    assert len(hist_data) == 3
    assert [row["status"] for row in hist_data] == ["up", "down", "up"]


def test_json_logging_formatter_emits_structured_json() -> None:
    import logging

    from pulsewatch.infrastructure.logging import configure_logging

    configure_logging("INFO", "json")
    root = logging.getLogger()
    assert len(root.handlers) == 1
    formatter = root.handlers[0].formatter
    assert formatter is not None

    record = logging.LogRecord(
        name="pulsewatch.test",
        level=logging.ERROR,
        pathname=__file__,
        lineno=1,
        msg="structured failure",
        args=(),
        exc_info=None,
    )
    parsed = json.loads(formatter.format(record))
    assert parsed["level"] == "ERROR"
    assert parsed["message"] == "structured failure"
    assert parsed["logger"] == "pulsewatch.test"
    configure_logging("INFO", "pretty")
