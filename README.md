# PulseWatch

Production-grade asynchronous web monitoring, change detection, and alerting service written in Python 3.12+.

PulseWatch tracks **uptime & latency**, **HTML/JSON content changes** (with unified diffs), and **price / numeric thresholds** (with multi-locale currency parsing) across concurrent targets, persisting check history in SQLite and dispatching alerts to pluggable notifiers (Console, JSONL audit log, Generic/Slack/Discord signed webhooks).

## Architecture

PulseWatch follows a **Clean / Hexagonal Architecture (Ports & Adapters)** separating pure domain logic from I/O infrastructure:

```mermaid
flowchart LR
    CLI["CLI (Typer + Rich)"] --> App["Application Layer<br/>(Runner, Scheduler, Reporting)"]
    App --> Domain["Domain Layer<br/>(Models, Parsers, Evaluator)"]
    App --> Ports["Ports (Protocols)<br/>HttpFetcher / Repository / Notifier"]
    Infra["Infrastructure Adapters<br/>(httpx, aiosqlite, Webhooks, YAML/Pydantic)"] -. implements .-> Ports
```

- **`src/pulsewatch/domain/`** — Pure business models, exceptions, HTML/JSON/price parsers, and stateful transition/rule evaluator (zero network or DB dependencies).
- **`src/pulsewatch/ports/`** — `typing.Protocol` interfaces enabling dependency injection and deterministic testing.
- **`src/pulsewatch/application/`** — Bounded-concurrency monitor runner (`asyncio.Semaphore`), continuous per-target async scheduler with graceful shutdown, and analytics/reporting service.
- **`src/pulsewatch/infrastructure/`** — `httpx` fetcher (exponential backoff + jitter, conditional `ETag`/`Last-Modified` `304` handling), `aiosqlite` repository (WAL mode, indexed history), Pydantic v2 YAML config loader (with `${ENV_VAR}` interpolation), and pluggable notifiers (Console, JSONL file, HMAC-SHA256 signed Webhook for Generic/Slack/Discord).
- **`src/pulsewatch/cli/`** — Rich terminal CLI (`init`, `validate`, `check`, `watch`, `status`, `history`).

## Key Features

- **3 Monitoring Modes**:
  - `uptime`: Validates expected HTTP status code, max latency threshold (ms), and optional required keyword.
  - `content`: Extracts text via CSS selector or JSON dot-path, normalizes whitespace, hashes with SHA-256, and generates unified diffs on change.
  - `price`: Extracts numeric prices from HTML/JSON across locales (`₺1.299,90`, `$49.99`, `€ 2.300,50`, `1,250.00`), tracks deltas, and triggers alerts on target thresholds or percentage swings.
- **Resilient Async Execution**:
  - Configurable bounded concurrency (`max_concurrency`) via `asyncio.Semaphore`.
  - Per-target failure isolation: one failing endpoint never aborts the batch.
  - Automatic retries with exponential backoff and jitter on transient errors (`429`, `5xx`, timeouts, network errors).
  - Bandwidth optimization with conditional HTTP headers (`ETag` / `If-None-Match`, `Last-Modified` / `If-Modified-Since`).
- **Smart Alerting & Anti-Fatigue**:
  - Incident state transitions (`UP → DOWN`, `DOWN → RECOVERED`, `CONTENT_CHANGED`, `PRICE_DROP`, `PRICE_CHANGE`, `LATENCY_HIGH`).
  - Per-monitor alert cooldown windows (`cooldown_seconds`).
  - Optional HMAC-SHA256 signing (`X-PulseWatch-Signature`) on outbound webhooks.
- **Engineering Quality**:
  - Strict `mypy` static type checking (`strict = true`, PEP 561 `py.typed`).
  - Comprehensive `ruff` linting and formatting.
  - High-coverage unit, integration, and CLI test suite with `pytest` & `pytest-asyncio`.

## Quickstart

```bash
# 1. Create virtual environment and install with dev dependencies
python -m venv .venv
# Windows PowerShell:
.\.venv\Scripts\Activate.ps1
# macOS / Linux:
# source .venv/bin/activate

pip install -e ".[dev]"

# 2. Generate a starter configuration file
pulsewatch init --output monitors.yaml

# 3. Validate configuration
pulsewatch validate --config monitors.yaml

# 4. Run a one-shot check across all enabled monitors
pulsewatch check --config monitors.yaml

# 5. Inspect aggregated uptime, latency, and latest prices
pulsewatch status --db data/pulsewatch.db

# 6. View check history for a specific monitor
pulsewatch history python-org-uptime --db data/pulsewatch.db --limit 10

# 7. Run continuously with per-target scheduling (Ctrl+C for graceful shutdown)
pulsewatch watch --config monitors.yaml
```

## Configuration Reference

Monitors and notifiers are defined in YAML (see [`configs/monitors.example.yaml`](configs/monitors.example.yaml)). Environment variables in string values are expanded using `${VAR_NAME}` or `${VAR_NAME:-default}` syntax.

## Quality Checks & Testing

```bash
# Linting & formatting
ruff check src tests
ruff format --check src tests

# Strict static type checking
mypy src

# Test suite with branch coverage
pytest --cov=pulsewatch --cov-report=term-missing
```

## License

MIT
