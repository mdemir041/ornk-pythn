"""Shared pytest fixtures and test doubles."""

from __future__ import annotations

import json
import threading
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import pytest


@dataclass
class MockServerState:
    """Mutable state served by the local ephemeral HTTP test server."""

    uptime_status: int = 200
    uptime_body: str = "Service healthy - PulseWatch OK"
    content_html: str = (
        "<html><body><main><h1 class='headline'>Release v1.0</h1></main></body></html>"
    )
    price_amount: str = "1499.90"
    etag: str = '"v1-etag"'


@dataclass
class LocalHttpServer:
    """Handle to a running local HTTP server for end-to-end integration tests."""

    base_url: str
    state: MockServerState
    requests_received: list[str] = field(default_factory=list)


@pytest.fixture
def fixed_now() -> datetime:
    """Deterministic UTC timestamp for pure domain tests."""
    return datetime(2026, 6, 15, 12, 0, 0, tzinfo=UTC)


@pytest.fixture
def local_http_server() -> Iterator[LocalHttpServer]:
    """Start a real local HTTP server bound to an ephemeral port on 127.0.0.1."""
    state = MockServerState()
    requests_received: list[str] = []

    class _Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:
            requests_received.append(self.path)
            if self.path == "/health":
                body = state.uptime_body.encode("utf-8")
                self.send_response(state.uptime_status)
                self.send_header("Content-Type", "text/plain; charset=utf-8")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            if self.path == "/news":
                if self.headers.get("If-None-Match") == state.etag:
                    self.send_response(304)
                    self.send_header("ETag", state.etag)
                    self.end_headers()
                    return
                body = state.content_html.encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "text/html; charset=utf-8")
                self.send_header("ETag", state.etag)
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)
                return

            if self.path == "/api/product":
                payload = json.dumps(
                    {"product": {"title": "Laptop Pro", "price": f"₺{state.price_amount}"}}
                ).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json; charset=utf-8")
                self.send_header("Content-Length", str(len(payload)))
                self.end_headers()
                self.wfile.write(payload)
                return

            self.send_response(404)
            self.end_headers()

        def log_message(self, format: str, *args: Any) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()

    try:
        yield LocalHttpServer(
            base_url=f"http://127.0.0.1:{port}",
            state=state,
            requests_received=requests_received,
        )
    finally:
        server.shutdown()
        server.server_close()
        thread.join(timeout=2.0)
