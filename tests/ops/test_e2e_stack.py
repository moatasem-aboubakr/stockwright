"""scripts/e2e_stack.py: the throwaway full-stack test environment is torn down on every way out.

No real stack is started here: the database helpers and the stack itself are replaced by fakes, so these tests
check only the script's own teardown logic (a failed bootstrap, SIGTERM while the test command runs).
"""

from __future__ import annotations

import argparse
import contextlib
import importlib.util
import os
import signal
import sys
import time
from collections.abc import Iterator
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from .support import REPO_ROOT


def _load_script() -> ModuleType:
    spec = importlib.util.spec_from_file_location("e2e_stack", REPO_ROOT / "scripts" / "e2e_stack.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module  # dataclasses look their module up while the class is created
    spec.loader.exec_module(module)
    return module


e2e_stack = _load_script()


@pytest.fixture
def restore_sigterm() -> Iterator[None]:
    previous = signal.getsignal(signal.SIGTERM)
    try:
        yield
    finally:
        signal.signal(signal.SIGTERM, previous)


def test_database_is_dropped_when_bootstrap_fails_after_create(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    import db_support  # noqa: PLC0415 - tests/ is on sys.path (pytest rootdir conftest)

    dropped: list[str] = []

    def failing_bootstrap(admin_url: str, name: str) -> Any:
        # CREATE DATABASE succeeded, then init.sql or a migration failed.
        raise RuntimeError("migration failed")

    monkeypatch.setattr(db_support, "bootstrap_database", failing_bootstrap)
    monkeypatch.setattr(db_support, "drop_database", lambda admin_url, name: dropped.append(name))
    monkeypatch.setattr(e2e_stack.tempfile, "mkdtemp", lambda prefix: str(tmp_path / "work"))
    args = e2e_stack.build_parser().parse_args(["--admin-url", "postgresql://unused/postgres"])

    with pytest.raises(RuntimeError, match="migration failed"), e2e_stack.running_stack(args):
        pytest.fail("the stack must not come up")

    assert len(dropped) == 1
    assert dropped[0].startswith("sw_e2e_")
    assert not (tmp_path / "work").exists()


class _FakeStack:
    def __init__(self) -> None:
        self.torn_down_at: float | None = None

    def test_env(self) -> dict[str, str]:
        return dict(os.environ)


@pytest.mark.usefixtures("restore_sigterm")
def test_sigterm_stops_the_command_and_tears_the_stack_down(
    monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    stack = _FakeStack()

    @contextlib.contextmanager
    def fake_running_stack(_args: argparse.Namespace) -> Iterator[_FakeStack]:
        try:
            yield stack
        finally:
            stack.torn_down_at = time.monotonic()

    monkeypatch.setattr(e2e_stack, "running_stack", fake_running_stack)
    pid_file = tmp_path / "child.pid"
    # The command signals the script itself (as `kill <script pid>` would), then would run for a minute.
    child = (
        "import os, signal, sys, time; "
        f"open({str(pid_file)!r}, 'w').write(str(os.getpid())); "
        "os.kill(os.getppid(), signal.SIGTERM); time.sleep(60)"
    )
    started = time.monotonic()
    code = e2e_stack.main(["--", sys.executable, "-c", child])

    assert code == 128 + signal.SIGTERM
    assert stack.torn_down_at is not None
    assert stack.torn_down_at - started < 20, "SIGTERM must not wait for the command to finish"
    child_pid = int(pid_file.read_text())
    with pytest.raises(ProcessLookupError):
        os.kill(child_pid, 0)


def test_admin_url_follows_the_test_database_url_like_conftest(monkeypatch: pytest.MonkeyPatch) -> None:
    # tests/conftest.py and CI point at another server with STOCKWRIGHT_TEST_DATABASE_URL; the stack must too.
    ci_url = "postgresql://postgres:postgres@127.0.0.1:5432/postgres"
    monkeypatch.delenv("STOCKWRIGHT_TEST_ADMIN_URL", raising=False)
    monkeypatch.setenv("STOCKWRIGHT_TEST_DATABASE_URL", ci_url)
    assert e2e_stack.build_parser().parse_args([]).admin_url == ci_url

    # The older alias still works when the documented variable is unset.
    alias_url = "postgresql://postgres:x@127.0.0.1:6543/postgres"
    monkeypatch.delenv("STOCKWRIGHT_TEST_DATABASE_URL")
    monkeypatch.setenv("STOCKWRIGHT_TEST_ADMIN_URL", alias_url)
    assert e2e_stack.build_parser().parse_args([]).admin_url == alias_url

    monkeypatch.delenv("STOCKWRIGHT_TEST_ADMIN_URL")
    assert e2e_stack.build_parser().parse_args([]).admin_url.endswith("@127.0.0.1:54329/postgres")
