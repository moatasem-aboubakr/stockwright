"""Database failures seen by the API and the worker (ARCHITECTURE §11 "DB unavailable").

The shared PostgreSQL container is never restarted: outages are injected per throwaway database by
terminating its backends (``pg_terminate_backend``) and by refusing new connections to it
(``ALTER DATABASE ... ALLOW_CONNECTIONS false``), which is what a restart or failover looks like to clients.
"""

from __future__ import annotations

import threading
import time
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from typing import TYPE_CHECKING, Any

import psycopg
import pytest
import worker_jobs
from fastapi.testclient import TestClient
from platform_support import CLIENT_IP, ORIGIN, PASSWORD, Account, Browser, error_code, unique_email
from psycopg import sql
from pydantic import SecretStr
from sqlalchemy import Engine, text
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session

from stockwright.app.config import Settings
from stockwright.app.context import Platform
from stockwright.app.db import MIGRATION_HEAD, utcnow
from stockwright.app.main import create_app
from stockwright.app.models import User
from stockwright.app.services import uploads
from stockwright.app.services.jobs import enqueue
from stockwright.app.worker import queue
from stockwright.app.worker.executors import InlineExecutor
from stockwright.app.worker.runner import Worker

if TYPE_CHECKING:
    from db_support import TestDatabase

pytestmark = pytest.mark.db


def _terminate_app_backends(admin_url: str, database: str) -> int:
    """Terminate every application connection to ``database`` (from a superuser session elsewhere)."""
    with psycopg.connect(admin_url, autocommit=True) as admin:
        row = admin.execute(
            "SELECT count(*) FILTER (WHERE pg_terminate_backend(pid)) FROM pg_stat_activity"
            " WHERE datname = %s AND application_name = 'stockwright'",
            (database,),
        ).fetchone()
    assert row is not None
    return int(row[0])


@contextmanager
def _isolated_platform(settings: Settings, **overrides: Any) -> Iterator[tuple[Platform, TestClient]]:
    shared = Platform.build(settings.model_copy(update=overrides))
    try:
        with TestClient(create_app(platform=shared), base_url=ORIGIN, client=(CLIENT_IP, 50000)) as client:
            yield shared, client
    finally:
        shared.database.dispose()


def _signed_in(platform: Platform, client: TestClient) -> Browser:
    address = unique_email("outage")
    with platform.database.transaction() as db:
        user = User(
            email=address,
            password_hash=platform.passwords.hash(PASSWORD),
            display_name="Outage",
            email_verified_at=utcnow(),
        )
        db.add(user)
    browser = Browser(client)
    assert browser.login(address).status_code == 200
    return browser


def test_killed_idle_connections_are_replaced_without_an_error(
    browser: Browser, make_account: Callable[..., Account], database: TestDatabase, admin_url: str
) -> None:
    owner = make_account("owner")
    org = owner.browser.post("/api/v1/orgs", {"name": "Pool"}).json()["id"]
    assert owner.browser.get(f"/api/v1/orgs/{org}/uploads").status_code == 200
    assert _terminate_app_backends(admin_url, database.name) >= 1  # what a database restart does to the pool
    # The pool's pre-ping finds the dead connections on checkout and opens new ones.
    assert owner.browser.get(f"/api/v1/orgs/{org}/uploads").status_code == 200
    assert browser.get("/api/v1/readyz").json() == {"status": "ready", "migration": MIGRATION_HEAD}


def test_connection_lost_during_a_request_is_a_503_and_the_next_request_succeeds(
    make_account: Callable[..., Account], database: TestDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    owner = make_account("owner")
    org = owner.browser.post("/api/v1/orgs", {"name": "Mid request"}).json()["id"]
    real_list = uploads.list_uploads

    def list_after_losing_the_connection(db: Session, *args: Any, **kwargs: Any) -> Any:
        pid = db.execute(text("SELECT pg_backend_pid()")).scalar_one()
        with psycopg.connect(database.admin_url, autocommit=True) as admin:
            admin.execute("SELECT pg_terminate_backend(%s)", (pid,))
        return real_list(db, *args, **kwargs)

    monkeypatch.setattr(uploads, "list_uploads", list_after_losing_the_connection)
    failed = owner.browser.get(f"/api/v1/orgs/{org}/uploads")
    assert failed.status_code == 503
    assert error_code(failed) == "database_unavailable"
    assert failed.headers["X-Request-ID"]
    assert "Retry-After" not in failed.headers
    monkeypatch.setattr(uploads, "list_uploads", real_list)
    assert owner.browser.get(f"/api/v1/orgs/{org}/uploads").status_code == 200


def test_a_database_refusing_connections_fails_fast_with_503_and_recovers(
    settings: Settings, scratch_database: TestDatabase, admin_url: str
) -> None:
    name = scratch_database.name
    with _isolated_platform(settings, database_url=SecretStr(scratch_database.app_sqlalchemy_url)) as (
        platform,
        client,
    ):
        browser = _signed_in(platform, client)
        org = browser.post("/api/v1/orgs", {"name": "Outage"}).json()["id"]
        assert browser.get(f"/api/v1/orgs/{org}/uploads").status_code == 200

        with psycopg.connect(admin_url, autocommit=True) as admin:
            admin.execute(sql.SQL("ALTER DATABASE {} ALLOW_CONNECTIONS false").format(sql.Identifier(name)))
            try:
                _terminate_app_backends(admin_url, name)
                started = time.monotonic()
                ready = client.get("/api/v1/readyz")
                read = browser.get(f"/api/v1/orgs/{org}/uploads")
                login = Browser(client).login(browser.email or "")
                elapsed = time.monotonic() - started
                live = client.get("/api/v1/healthz")
            finally:
                admin.execute(
                    sql.SQL("ALTER DATABASE {} ALLOW_CONNECTIONS true").format(sql.Identifier(name))
                )
        assert (ready.status_code, error_code(ready)) == (503, "database_unavailable")
        assert (read.status_code, error_code(read)) == (503, "database_unavailable")
        assert (login.status_code, error_code(login)) == (503, "database_unavailable")
        assert elapsed < 5  # refused connections fail at once (an unreachable host waits CONNECT_TIMEOUT)
        assert live.status_code == 200  # liveness does not depend on the database: no restart loop

        # Recovery needs no restart: the next requests open fresh connections.
        assert client.get("/api/v1/readyz").json() == {"status": "ready", "migration": MIGRATION_HEAD}
        assert browser.get(f"/api/v1/orgs/{org}/uploads").status_code == 200  # the session survived


def test_statement_and_lock_timeouts_fail_the_request_with_503(
    settings: Settings, database: TestDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    with _isolated_platform(settings, database_statement_timeout_ms=200, database_lock_timeout_ms=200) as (
        platform,
        client,
    ):
        browser = _signed_in(platform, client)
        org = browser.post("/api/v1/orgs", {"name": "Timeouts"}).json()["id"]
        real_list = uploads.list_uploads

        def slow_list(db: Session, *args: Any, **kwargs: Any) -> Any:
            db.execute(text("SELECT pg_sleep(2)"))
            return real_list(db, *args, **kwargs)

        monkeypatch.setattr(uploads, "list_uploads", slow_list)
        started = time.monotonic()
        slow = browser.get(f"/api/v1/orgs/{org}/uploads")
        assert time.monotonic() - started < 2  # cancelled by statement_timeout, not waited out
        assert (slow.status_code, error_code(slow)) == (503, "database_unavailable")
        monkeypatch.setattr(uploads, "list_uploads", real_list)
        assert browser.get(f"/api/v1/orgs/{org}/uploads").status_code == 200

        # Another transaction holds the organisation row (e.g. a long promotion): requests that need the
        # same lock give up after lock_timeout instead of piling up.
        with psycopg.connect(database.admin_url) as holder:
            holder.execute("SELECT 1 FROM organizations WHERE id = %s FOR UPDATE", (org,))
            started = time.monotonic()
            blocked = browser.post(f"/api/v1/orgs/{org}/cycles")
            waited = time.monotonic() - started
            holder.rollback()
        assert (blocked.status_code, error_code(blocked)) == (503, "database_unavailable")
        assert waited < 2
        assert browser.post(f"/api/v1/orgs/{org}/cycles").status_code == 202


def test_an_exhausted_connection_pool_is_a_503_not_a_hang(settings: Settings) -> None:
    with _isolated_platform(
        settings, database_pool_size=1, database_max_overflow=0, database_pool_timeout_seconds=0.5
    ) as (platform, client):
        browser = _signed_in(platform, client)
        with platform.database.engine.connect():  # the only connection is busy elsewhere
            started = time.monotonic()
            response = browser.get("/api/v1/auth/me")
            waited = time.monotonic() - started
        assert (response.status_code, error_code(response)) == (503, "database_unavailable")
        assert waited < 3
        assert browser.get("/api/v1/auth/me").status_code == 200


def test_the_worker_loop_survives_database_errors_and_resumes(
    platform: Platform, database: TestDatabase, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Regression: an OperationalError from claim or reap used to propagate out of run_forever and end the
    worker process; it is now logged and retried with a capped backoff."""
    fast = platform.settings.model_copy(update={"worker_poll_interval_seconds": 0.01})
    worker = Worker(fast, platform.database, InlineExecutor(fast, platform.database), worker_id="outage")
    failures = {"claim": 2, "reap": 1}
    real_claim, real_reap = queue.claim, queue.reap

    def failing(name: str, real: Callable[..., Any]) -> Callable[..., Any]:
        def call(engine: Engine, *args: Any, **kwargs: Any) -> Any:
            if failures[name] > 0:
                failures[name] -= 1
                raise OperationalError("SELECT", {}, ConnectionRefusedError("connection refused"))
            return real(engine, *args, **kwargs)

        return call

    monkeypatch.setattr(queue, "claim", failing("claim", real_claim))
    monkeypatch.setattr(queue, "reap", failing("reap", real_reap))
    with platform.database.transaction() as db:
        job_id = enqueue(db, worker_jobs.ECHO, org_id=None, payload={"after": "outage"}).id
    errors: list[BaseException] = []

    def run() -> None:
        try:
            worker.run_forever(install_signal_handlers=False)
        except BaseException as exc:
            errors.append(exc)

    thread = threading.Thread(target=run)
    thread.start()
    try:
        with psycopg.connect(database.admin_url, autocommit=True) as admin:
            deadline = time.monotonic() + 20
            status = None
            while time.monotonic() < deadline:
                row = admin.execute("SELECT status FROM jobs WHERE id = %s", (job_id,)).fetchone()
                status = row[0] if row else None
                if status == "succeeded" or errors:
                    break
                time.sleep(0.05)
    finally:
        worker.request_stop()
        thread.join(20)
    assert errors == []
    assert status == "succeeded"
    assert failures == {"claim": 0, "reap": 0}
