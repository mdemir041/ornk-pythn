"""Tests for YAML config loading, env interpolation, and Pydantic validation."""

from __future__ import annotations

from decimal import Decimal
from pathlib import Path

import pytest

from pulsewatch.domain.exceptions import ConfigError
from pulsewatch.infrastructure.config import WebhookNotifierConfig, load_config


def test_load_valid_config_with_env_interpolation_and_tag_filtering(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.setenv("TEST_HOOK_SECRET", "super-secret-key")
    cfg_file = tmp_path / "monitors.yaml"
    cfg_file.write_text(
        """
settings:
  db_path: custom.db
  max_concurrency: 4
  default_timeout_seconds: 12.0
  default_retries: 3

notifiers:
  - name: cli
    type: console
  - name: hook
    type: webhook
    url: https://hooks.example.com/${HOOK_PATH:-default-hook}
    format: slack
    secret: ${TEST_HOOK_SECRET}

monitors:
  - id: site-up
    name: Site Uptime
    url: https://example.com
    kind: uptime
    tags: [prod, core]
  - id: item-price
    name: Item Price
    url: https://api.example.com/item
    kind: price
    json_path: data.price
    target_price: "99.90"
    tags: [pricing]
  - id: disabled-one
    name: Disabled
    url: https://example.com/off
    kind: uptime
    enabled: false
    tags: [prod]
""",
        encoding="utf-8",
    )

    loaded = load_config(cfg_file)
    assert loaded.settings.max_concurrency == 4
    assert isinstance(loaded.notifiers[1], WebhookNotifierConfig)
    assert loaded.notifiers[1].url == "https://hooks.example.com/default-hook"
    assert loaded.notifiers[1].secret == "super-secret-key"

    all_enabled = loaded.enabled_targets()
    assert [t.id for t in all_enabled] == ["site-up", "item-price"]
    assert all_enabled[0].timeout_seconds == 12.0
    assert all_enabled[0].retries == 3
    assert all_enabled[1].target_price == Decimal("99.90")

    prod_only = loaded.enabled_targets(tag="prod")
    assert [t.id for t in prod_only] == ["site-up"]


def test_missing_file_raises_config_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="not found"):
        load_config(tmp_path / "does-not-exist.yaml")


def test_missing_env_variable_raises_config_error(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    monkeypatch.delenv("MISSING_REQUIRED_VAR", raising=False)
    cfg_file = tmp_path / "bad-env.yaml"
    cfg_file.write_text(
        """
monitors:
  - id: m1
    name: M1
    url: https://example.com
    kind: uptime
    headers:
      Authorization: Bearer ${MISSING_REQUIRED_VAR}
""",
        encoding="utf-8",
    )
    with pytest.raises(ConfigError, match="MISSING_REQUIRED_VAR"):
        load_config(cfg_file)


@pytest.mark.parametrize(
    ("yaml_body", "expected_error"),
    [
        (
            """
monitors:
  - id: bad-price
    name: Missing extractor
    url: https://example.com
    kind: price
""",
            "Price monitors require",
        ),
        (
            """
monitors:
  - id: both-extractors
    name: Ambiguous
    url: https://example.com
    kind: content
    selector: h1
    json_path: data.title
""",
            "not both",
        ),
        (
            """
monitors:
  - id: dup
    name: One
    url: https://example.com
    kind: uptime
  - id: dup
    name: Two
    url: https://example.com/2
    kind: uptime
""",
            "Duplicate monitor id",
        ),
        (
            """
monitors:
  - id: bad-url
    name: Bad URL
    url: ftp://example.com
    kind: uptime
""",
            "http:// or https://",
        ),
    ],
)
def test_invalid_configs_fail_strict_validation(
    tmp_path: Path,
    yaml_body: str,
    expected_error: str,
) -> None:
    cfg_file = tmp_path / "invalid.yaml"
    cfg_file.write_text(yaml_body, encoding="utf-8")
    with pytest.raises(ConfigError, match=expected_error):
        load_config(cfg_file)
