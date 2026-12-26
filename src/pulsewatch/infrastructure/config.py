"""Pydantic v2 configuration models, environment interpolation, and YAML loader."""

from __future__ import annotations

import os
import re
from decimal import Decimal
from enum import StrEnum
from pathlib import Path
from typing import Annotated, Literal

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from pulsewatch.domain.exceptions import ConfigError
from pulsewatch.domain.models import MonitorKind, MonitorTarget

_ENV_VAR_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)(?::-(.*?))?\}")
_MONITOR_ID_RE = re.compile(r"^[a-zA-Z0-9][a-zA-Z0-9._-]{0,63}$")


class WebhookFormat(StrEnum):
    """Supported webhook payload formats."""

    GENERIC = "generic"
    SLACK = "slack"
    DISCORD = "discord"


class RuntimeSettings(BaseSettings):
    """Global service settings loaded from YAML and overridable via PULSEWATCH_* env vars."""

    model_config = SettingsConfigDict(
        env_prefix="PULSEWATCH_",
        extra="forbid",
    )

    db_path: Path = Path("data/pulsewatch.db")
    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    log_format: Literal["pretty", "json"] = "pretty"
    max_concurrency: int = Field(default=10, ge=1, le=100)
    default_timeout_seconds: float = Field(default=15.0, gt=0.0, le=120.0)
    default_retries: int = Field(default=2, ge=0, le=10)
    user_agent: str = "PulseWatch/0.1.0"


class ConsoleNotifierConfig(BaseModel):
    """Rich terminal alert notifier configuration."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=64)
    type: Literal["console"] = "console"
    enabled: bool = True


class FileNotifierConfig(BaseModel):
    """JSONL file audit notifier configuration."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=64)
    type: Literal["file"] = "file"
    enabled: bool = True
    path: Path = Path("data/alerts.jsonl")


class WebhookNotifierConfig(BaseModel):
    """Async HTTP webhook notifier configuration."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=64)
    type: Literal["webhook"] = "webhook"
    enabled: bool = True
    url: str = Field(min_length=8)
    format: WebhookFormat = WebhookFormat.GENERIC
    secret: str | None = None
    timeout_seconds: float = Field(default=10.0, gt=0.0, le=60.0)

    @field_validator("url")
    @classmethod
    def _validate_url(cls, value: str) -> str:
        if not value.startswith(("http://", "https://")):
            raise ValueError("Webhook URL must start with http:// or https://")
        return value


type NotifierConfig = Annotated[
    ConsoleNotifierConfig | FileNotifierConfig | WebhookNotifierConfig,
    Field(discriminator="type"),
]


class MonitorConfig(BaseModel):
    """Validated declarative monitor specification."""

    model_config = ConfigDict(extra="forbid")

    id: str = Field(min_length=1, max_length=64)
    name: str = Field(min_length=1, max_length=120)
    url: str = Field(min_length=8)
    kind: MonitorKind
    enabled: bool = True
    interval_seconds: int = Field(default=60, ge=5, le=86400)
    timeout_seconds: float | None = Field(default=None, gt=0.0, le=120.0)
    retries: int | None = Field(default=None, ge=0, le=10)
    headers: dict[str, str] = Field(default_factory=dict)
    expected_status: int = Field(default=200, ge=100, le=599)
    max_latency_ms: float | None = Field(default=None, gt=0.0)
    required_keyword: str | None = None
    selector: str | None = None
    json_path: str | None = None
    ignore_whitespace: bool = True
    currency: str = Field(default="USD", min_length=1, max_length=10)
    target_price: Decimal | None = Field(default=None, ge=Decimal(0))
    min_change_percent: float | None = Field(default=None, ge=0.0, le=1000.0)
    cooldown_seconds: int = Field(default=300, ge=0, le=604800)
    tags: list[str] = Field(default_factory=list)

    @field_validator("id")
    @classmethod
    def _validate_id(cls, value: str) -> str:
        if not _MONITOR_ID_RE.match(value):
            raise ValueError(
                "Monitor id must start with alphanumeric and contain only "
                "letters, numbers, '.', '_', or '-'."
            )
        return value

    @field_validator("url")
    @classmethod
    def _validate_url(cls, value: str) -> str:
        if not value.startswith(("http://", "https://")):
            raise ValueError("Monitor URL must start with http:// or https://")
        return value

    @model_validator(mode="after")
    def _validate_kind_constraints(self) -> MonitorConfig:
        if self.selector is not None and self.json_path is not None:
            raise ValueError("Configure either 'selector' or 'json_path', not both.")
        if self.kind is MonitorKind.PRICE and self.selector is None and self.json_path is None:
            raise ValueError("Price monitors require either 'selector' or 'json_path'.")
        return self

    def to_domain(self, defaults: RuntimeSettings) -> MonitorTarget:
        """Convert validated configuration into an immutable domain MonitorTarget."""
        return MonitorTarget(
            id=self.id,
            name=self.name,
            url=self.url,
            kind=self.kind,
            enabled=self.enabled,
            interval_seconds=self.interval_seconds,
            timeout_seconds=(
                self.timeout_seconds
                if self.timeout_seconds is not None
                else defaults.default_timeout_seconds
            ),
            retries=self.retries if self.retries is not None else defaults.default_retries,
            headers=dict(self.headers),
            expected_status=self.expected_status,
            max_latency_ms=self.max_latency_ms,
            required_keyword=self.required_keyword,
            selector=self.selector,
            json_path=self.json_path,
            ignore_whitespace=self.ignore_whitespace,
            currency=self.currency,
            target_price=self.target_price,
            min_change_percent=self.min_change_percent,
            cooldown_seconds=self.cooldown_seconds,
            tags=tuple(self.tags),
        )


def _default_notifiers() -> list[NotifierConfig]:
    return [ConsoleNotifierConfig(name="console")]


class AppConfig(BaseModel):
    """Top-level PulseWatch application configuration."""

    model_config = ConfigDict(extra="forbid")

    settings: RuntimeSettings = Field(default_factory=RuntimeSettings)
    notifiers: list[NotifierConfig] = Field(default_factory=_default_notifiers)
    monitors: list[MonitorConfig] = Field(min_length=1)

    @model_validator(mode="after")
    def _validate_uniqueness(self) -> AppConfig:
        seen_monitors: set[str] = set()
        for monitor in self.monitors:
            if monitor.id in seen_monitors:
                raise ValueError(f"Duplicate monitor id: '{monitor.id}'")
            seen_monitors.add(monitor.id)

        seen_notifiers: set[str] = set()
        for notifier in self.notifiers:
            if notifier.name in seen_notifiers:
                raise ValueError(f"Duplicate notifier name: '{notifier.name}'")
            seen_notifiers.add(notifier.name)

        return self

    def enabled_targets(self, *, tag: str | None = None) -> list[MonitorTarget]:
        """Return enabled domain MonitorTarget instances, optionally filtered by tag."""
        targets = [monitor.to_domain(self.settings) for monitor in self.monitors if monitor.enabled]
        if tag is not None:
            return [target for target in targets if tag in target.tags]
        return targets


def _interpolate_env(value: object) -> object:
    """Recursively expand ${VAR} and ${VAR:-default} placeholders in YAML values."""
    if isinstance(value, str):

        def _replace(match: re.Match[str]) -> str:
            var_name = match.group(1)
            default_value = match.group(2)
            env_value = os.environ.get(var_name)
            if env_value is not None:
                return env_value
            if default_value is not None:
                return default_value
            raise ConfigError(f"Environment variable '{var_name}' is not set.")

        return _ENV_VAR_RE.sub(_replace, value)
    if isinstance(value, list):
        return [_interpolate_env(item) for item in value]
    if isinstance(value, dict):
        return {k: _interpolate_env(v) for k, v in value.items()}
    return value


def load_config(path: Path) -> AppConfig:
    """Load, interpolate, and strictly validate a YAML PulseWatch configuration file."""
    if not path.exists():
        raise ConfigError(f"Configuration file not found: {path}")

    try:
        raw_text = path.read_text(encoding="utf-8")
        raw_data: object = yaml.safe_load(raw_text)
    except (OSError, yaml.YAMLError) as exc:
        raise ConfigError(f"Failed to read YAML configuration '{path}': {exc}") from exc

    if not isinstance(raw_data, dict):
        raise ConfigError(f"Configuration file '{path}' must contain a top-level YAML mapping.")

    interpolated = _interpolate_env(raw_data)

    try:
        return AppConfig.model_validate(interpolated)
    except ValidationError as exc:
        raise ConfigError(f"Invalid configuration in '{path}':\n{exc}") from exc
