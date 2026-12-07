"""deploy/healthcheck.py: mode detection, the API readiness probe and the worker database probe."""

from __future__ import annotations

import http.server
import os
import threading
from collections.abc import Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import pytest

from .support import load_deploy_module

if TYPE_CHECKING:
    from db_support import TestDatabase

healthcheck = load_deploy_module("healthcheck")


class _Handler(http.server.BaseHTTPRequestHandler):
    status = 200

    def do_GET(self) -> None:
        self.send_response(self.status)
        self.end_headers()
        self.wfile.write(b"{}")

    def log_message(self, format: str, *args: object) -> None:
        return


@pytest.fixture
def server() -> Iterator[tuple[str, type[_Handler]]]:
    handler = type("Handler", (_Handler,), {"status": 200})
    httpd = http.server.HTTPServer(("127.0.0.1", 0), handler)
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{httpd.server_address[1]}/api/v1/readyz", handler
    finally:
        httpd.shutdown()
        httpd.server_close()


@pytest.mark.parametrize(
    ("argv", "expected"),
    [
        (["/opt/venv/bin/python", "/opt/venv/bin/stockwright", "api", "--host", "0.0.0.0"], "api"),  # noqa: S104
        (["/sbin/docker-init", "--", "stockwright", "worker"], "worker"),
        (["stockwright", "migrate"], None),
        (["stockwright"], None),
        (["postgres"], None),
        ([], None),
    ],
)
def test_detect_mode(argv: list[str], expected: str | None) -> None:
    assert healthcheck.detect_mode(argv) == expected


def test_api_url(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.delenv("STOCKWRIGHT_HEALTHCHECK_URL", raising=False)
    assert healthcheck.api_url(["stockwright", "api"]) == healthcheck.DEFAULT_URL
    assert (
        healthcheck.api_url(["stockwright", "api", "--port", "9000"]) == "http://127.0.0.1:9000/api/v1/readyz"
    )
    assert healthcheck.api_url(["stockwright", "api", "--port=9001"]) == "http://127.0.0.1:9001/api/v1/readyz"
    assert healthcheck.api_url(["stockwright", "api", "--port", "nope"]) == healthcheck.DEFAULT_URL
    assert healthcheck.api_url(["stockwright", "api", "--port", "70000"]) == healthcheck.DEFAULT_URL
    monkeypatch.setenv("STOCKWRIGHT_HEALTHCHECK_URL", "http://127.0.0.1:1/x")
    assert healthcheck.api_url(["stockwright", "api", "--port", "9000"]) == "http://127.0.0.1:1/x"


def test_api_ready(server: tuple[str, type[_Handler]]) -> None:
    url, _ = server
    assert healthcheck.check_api(url) == (True, "api ready")


def test_api_not_ready_when_readyz_fails(server: tuple[str, type[_Handler]]) -> None:
    url, handler = server
    handler.status = 503
    healthy, message = healthcheck.check_api(url)
    assert not healthy
    assert "503" in message


def test_api_probe_ignores_proxy_environment(
    server: tuple[str, type[_Handler]], monkeypatch: pytest.MonkeyPatch
) -> None:
    """deploy/.env reaches the containers verbatim; an egress proxy configured there must not capture the
    probe of the local API (it would report the proxy's state, here: unreachable)."""
    url, _ = server
    for key in ("NO_PROXY", "no_proxy"):
        monkeypatch.delenv(key, raising=False)
    for key in ("HTTP_PROXY", "http_proxy", "HTTPS_PROXY", "https_proxy", "ALL_PROXY", "all_proxy"):
        monkeypatch.setenv(key, "http://127.0.0.1:1")
    assert healthcheck.check_api(url, timeout=2) == (True, "api ready")


def test_api_unreachable() -> None:
    healthy, message = healthcheck.check_api("http://127.0.0.1:1/api/v1/readyz", timeout=1)
    assert not healthy
    assert "unreachable" in message


def test_api_refuses_non_http_urls() -> None:
    healthy, message = healthcheck.check_api("file:///etc/passwd")
    assert not healthy
    assert "refusing" in message


def test_main_exit_codes(
    server: tuple[str, type[_Handler]], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    url, handler = server
    monkeypatch.setenv("STOCKWRIGHT_HEALTHCHECK_URL", url)
    assert healthcheck.main(["api"]) == 0
    handler.status = 500
    assert healthcheck.main(["api"]) == 1
    assert healthcheck.main(["bogus"]) == 2
    assert "usage" in capsys.readouterr().out


def test_auto_mode_reads_the_container_command(
    tmp_path: Path, server: tuple[str, type[_Handler]], monkeypatch: pytest.MonkeyPatch
) -> None:
    url, handler = server
    cmdline = tmp_path / "cmdline"
    monkeypatch.setattr(healthcheck, "_PROC_CMDLINE", cmdline)
    monkeypatch.setenv("STOCKWRIGHT_HEALTHCHECK_URL", url)

    cmdline.write_bytes(b"/sbin/docker-init\0--\0stockwright\0api\0--port\x008000\0")
    assert healthcheck.read_container_command()[2:4] == ["stockwright", "api"]
    handler.status = 503
    assert healthcheck.main([]) == 1
    handler.status = 200
    assert healthcheck.main([]) == 0
    # One-shot commands are reported healthy; there is nothing long-running to probe.
    cmdline.write_bytes(b"stockwright\0migrate\0")
    assert healthcheck.main(["auto"]) == 0


def test_unreadable_cmdline_is_empty(tmp_path: Path) -> None:
    assert healthcheck.read_container_command(tmp_path / "missing") == []


def _clear_settings_env(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in list(os.environ):
        if key.startswith("STOCKWRIGHT_"):
            monkeypatch.delenv(key)


@pytest.mark.db
def test_worker_probe_reaches_the_database(database: TestDatabase, monkeypatch: pytest.MonkeyPatch) -> None:
    _clear_settings_env(monkeypatch)
    monkeypatch.setenv("STOCKWRIGHT_DATABASE_URL", database.app_sqlalchemy_url)
    assert healthcheck.check_worker() == (True, "worker database reachable")
    assert healthcheck.main(["worker"]) == 0


def test_worker_probe_fails_without_leaking_the_password(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    _clear_settings_env(monkeypatch)
    monkeypatch.setenv(
        "STOCKWRIGHT_DATABASE_URL",
        "postgresql+psycopg://stockwright_api:hunter2-secret@127.0.0.1:1/stockwright",
    )
    healthy, message = healthcheck.check_worker(timeout=1)
    assert not healthy
    assert "unreachable" in message
    assert healthcheck.main(["worker"]) == 1
    assert "hunter2-secret" not in capsys.readouterr().out + message


@pytest.mark.parametrize(
    ("key", "value"),
    [("STOCKWRIGHT_SECRET_ENCRYPTION_KEY", "too-short"), ("STOCKWRIGHT_DATABASE_URL", "")],
)
def test_worker_probe_reports_invalid_configuration(
    key: str, value: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    _clear_settings_env(monkeypatch)
    monkeypatch.setenv(key, value)
    healthy, message = healthcheck.check_worker(timeout=1)
    assert not healthy
    assert "configuration invalid" in message
