"""Worker failure injection with the real ``stockwright worker`` process (ARCHITECTURE §6 and §11).

* SIGKILL of the worker and its job child in the middle of a backtest: the job stays ``running`` until its
  heartbeat goes stale, a second worker's reaper re-queues it, and the re-run finishes it exactly once.
* SIGKILL of the worker process alone: its orphaned child still finishes and writes the result; the re-run
  after reaping recognises the finished backtest instead of writing a second candidate.
* SIGTERM: claiming stops, the running child is killed after the shutdown grace, the job is handed back
  without counting an attempt, and nothing of the worker is left running.
* A job over its wall-clock limit: the child is killed and the job fails with ``timeout``, no retry.
"""

from __future__ import annotations

import os
import signal
import time
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING, Any

import psycopg
import pytest
import worker_jobs
from platform_support import Account
from reliability_support import WorkerProcess, start_worker, wait_for

from stockwright.app.config import Settings
from stockwright.app.context import Platform
from stockwright.app.services.jobs import enqueue

if TYPE_CHECKING:
    from db_support import TestDatabase

pytestmark = pytest.mark.db

# Fast failure detection for the test (production: heartbeat 15 s, stale 120 s, backoff 30 s).
FAST_QUEUE: dict[str, Any] = {
    "job_heartbeat_seconds": 0.5,
    "job_stale_seconds": 3.0,
    "job_backoff_base_seconds": 0.0,
    "worker_poll_interval_seconds": 0.2,
    "log_level": "INFO",
    "log_json": True,
}
# A demand panel large enough that a backtest computes for a few seconds (600 SKUs x 72 weeks; about 1.7 s
# for 400 SKUs in-process on the development laptop), written directly as the weekly demand table.
PANEL_SKUS = 600
_PANEL_SQL = (
    "INSERT INTO products (org_id, sku) SELECT %(org)s, 'SKU' || lpad(i::text, 4, '0')"
    " FROM generate_series(1, %(n)s) i",
    "INSERT INTO demand_weekly (org_id, sku, week, quantity, mean_price)"
    " SELECT %(org)s, 'SKU' || lpad(i::text, 4, '0'), date '2025-01-06' + 7 * t,"
    " greatest(0, round(5 + (i %% 25) + (0.5 + (i %% 5) * 0.5) * t + ((i * 7 + t * 13) %% 5) - 2)), 2.5"
    " FROM generate_series(1, %(n)s) i, generate_series(0, 71) t",
)


@pytest.fixture
def admin_conn(database: TestDatabase) -> Iterator[psycopg.Connection]:
    """Superuser connection for inspection: tenant tables force row-level security even for their owner."""
    with psycopg.connect(database.admin_url, autocommit=True) as conn:
        yield conn


@pytest.fixture
def workers(tmp_path: Path) -> Iterator[Callable[..., WorkerProcess]]:
    started: list[WorkerProcess] = []

    def start(settings: Settings, name: str, **overrides: Any) -> WorkerProcess:
        worker = start_worker(settings, tmp_path / f"{name}.log", **overrides)
        started.append(worker)
        return worker

    yield start
    for worker in started:  # never leave a worker or an orphaned job child behind
        worker.kill_group()
        if worker.process.poll() is None:
            worker.wait(timeout=10)


def _job(conn: psycopg.Connection, job_id: uuid.UUID) -> dict[str, Any]:
    cursor = conn.execute(
        "SELECT status, attempts, error, locked_by, result FROM jobs WHERE id = %s", (job_id,)
    )
    row = cursor.fetchone()
    assert row is not None
    return dict(zip([c.name for c in cursor.description or []], row, strict=True))


def _backtest_status(conn: psycopg.Connection, backtest_id: str) -> str:
    row = conn.execute("SELECT status FROM backtests WHERE id = %s", (backtest_id,)).fetchone()
    assert row is not None
    return str(row[0])


def _candidates(conn: psycopg.Connection, backtest_id: str) -> list[str]:
    rows = conn.execute(
        "SELECT id::text FROM model_versions WHERE metrics->>'backtest_id' = %s", (backtest_id,)
    ).fetchall()
    return [r[0] for r in rows]


def _completions(conn: psycopg.Connection, backtest_id: str) -> int:
    row = conn.execute(
        "SELECT count(*) FROM audit_log WHERE action = 'backtest.completed' AND target_id = %s",
        (backtest_id,),
    ).fetchone()
    assert row is not None
    return int(row[0])


@pytest.fixture
def queued_backtest(
    make_account: Callable[..., Account],
    make_org: Callable[..., uuid.UUID],
    admin_conn: psycopg.Connection,
) -> str:
    """A queued backtest (and its job) for an organisation with 72 weeks of trending demand."""
    owner = make_account("owner")
    org_id = make_org(owner)
    for statement in _PANEL_SQL:
        admin_conn.execute(statement, {"org": org_id, "n": PANEL_SKUS})
    families = {"families": ["naive", "moving_average"]}
    response = owner.browser.post(f"/api/v1/orgs/{org_id}/backtests", families)
    assert response.status_code == 202, response.text
    backtest_id: str = response.json()["id"]
    return backtest_id


def _job_of(conn: psycopg.Connection, backtest_id: str) -> uuid.UUID:
    row = conn.execute("SELECT job_id FROM backtests WHERE id = %s", (backtest_id,)).fetchone()
    assert row is not None
    assert row[0] is not None
    job_id: uuid.UUID = row[0]
    return job_id


def _running_in_child(conn: psycopg.Connection, job_id: uuid.UUID, backtest_id: str) -> bool:
    return _job(conn, job_id)["status"] == "running" and _backtest_status(conn, backtest_id) == "running"


def _blocked_on_a_lock(conn: psycopg.Connection) -> bool:
    row = conn.execute(
        "SELECT count(*) FROM pg_stat_activity WHERE datname = current_database()"
        " AND application_name = 'stockwright' AND wait_event_type = 'Lock'"
    ).fetchone()
    return row is not None and row[0] > 0


@pytest.mark.parametrize("moment", ["computing", "writing"])
def test_sigkill_mid_backtest_is_reaped_and_completed_exactly_once(
    settings: Settings,
    *,
    database: TestDatabase,
    queued_backtest: str,
    admin_conn: psycopg.Connection,
    workers: Callable[..., WorkerProcess],
    moment: str,
) -> None:
    """``computing``: the kill lands inside the model fitting (nothing written yet). ``writing``: the
    computation has finished and the result transaction is open, held on a row lock taken by this test, when
    the kill lands; the half-written transaction must roll back as a whole."""
    backtest_id = queued_backtest
    job_id = _job_of(admin_conn, backtest_id)

    first = workers(settings, "first", **FAST_QUEUE)
    wait_for(lambda: _running_in_child(admin_conn, job_id, backtest_id), timeout=60, what="backtest running")
    assert len(first.job_children()) == 1  # the backtest runs in the worker's child process
    with psycopg.connect(database.admin_url) as blocker:
        if moment == "writing":
            blocker.execute("SELECT 1 FROM backtests WHERE id = %s FOR UPDATE", (backtest_id,))
            wait_for(lambda: _blocked_on_a_lock(admin_conn), timeout=60, what="the result write to block")
        else:
            time.sleep(0.3)
            assert not _blocked_on_a_lock(admin_conn)
        assert _candidates(admin_conn, backtest_id) == []  # nothing committed yet
        first.kill_group()  # as the OOM killer or a container kill would: the worker and its child at once
        blocker.rollback()
    killed_at = time.monotonic()
    first.kill_group()  # as the kernel's OOM killer or a container kill would: worker and child at once
    assert first.wait(timeout=10) == -signal.SIGKILL
    crashed = _job(admin_conn, job_id)
    assert crashed["status"] == "running"  # nobody is left to record anything
    assert crashed["locked_by"] is not None

    second = workers(settings, "second", **FAST_QUEUE)
    wait_for(lambda: _job(admin_conn, job_id)["status"] == "succeeded", timeout=120, what="job succeeded")
    recovered_after = time.monotonic() - killed_at
    print(f"[reliability] SIGKILL while {moment}: job finished {recovered_after:.1f} s after the kill")

    job = _job(admin_conn, job_id)
    assert job["attempts"] == 1  # the reaped attempt counts; the re-run succeeded
    assert job["error"] is None
    assert job["locked_by"] is None
    assert _backtest_status(admin_conn, backtest_id) == "succeeded"
    candidates = _candidates(admin_conn, backtest_id)
    assert len(candidates) == 1
    summary = admin_conn.execute("SELECT summary FROM backtests WHERE id = %s", (backtest_id,)).fetchone()
    assert summary is not None
    assert summary[0]["candidate_model_version_id"] == candidates[0]
    assert _completions(admin_conn, backtest_id) == 1
    assert "re-queued stale jobs" in second.output()
    # Detection is bounded by JOB_STALE_SECONDS plus one maintenance interval, then the re-run itself.
    assert recovered_after < 120

    os.kill(second.pid, signal.SIGTERM)
    assert second.wait(timeout=30) == 0
    assert second.group_members() == []


def test_orphaned_child_finishes_and_the_rerun_does_not_duplicate_the_result(
    settings: Settings,
    queued_backtest: str,
    admin_conn: psycopg.Connection,
    workers: Callable[..., WorkerProcess],
) -> None:
    backtest_id = queued_backtest
    job_id = _job_of(admin_conn, backtest_id)

    first = workers(settings, "first", **FAST_QUEUE)
    wait_for(lambda: _running_in_child(admin_conn, job_id, backtest_id), timeout=60, what="backtest running")
    os.kill(first.pid, signal.SIGKILL)  # the worker only: its spawned child is orphaned and keeps going
    assert first.wait(timeout=10) == -signal.SIGKILL
    wait_for(
        lambda: _backtest_status(admin_conn, backtest_id) == "succeeded",
        timeout=120,
        what="the orphaned child to finish the backtest",
    )
    assert _job(admin_conn, job_id)["status"] == "running"  # finished, but nobody recorded the job outcome
    wait_for(lambda: first.job_children() == [], timeout=30, what="the orphaned child to exit")

    second = workers(settings, "second", **FAST_QUEUE)
    wait_for(lambda: _job(admin_conn, job_id)["status"] == "succeeded", timeout=60, what="job succeeded")
    job = _job(admin_conn, job_id)
    assert job["attempts"] == 1
    assert job["result"] == {"backtest_id": backtest_id, "already_finished": True}
    assert len(_candidates(admin_conn, backtest_id)) == 1
    assert _completions(admin_conn, backtest_id) == 1

    os.kill(second.pid, signal.SIGTERM)
    assert second.wait(timeout=30) == 0


def _enqueue(platform: Platform, kind: str, **payload: object) -> uuid.UUID:
    with platform.database.transaction() as db:
        return enqueue(db, kind, org_id=None, payload=dict(payload)).id


def test_sigterm_hands_the_running_job_back_and_leaves_no_process(
    platform: Platform,
    settings: Settings,
    admin_conn: psycopg.Connection,
    workers: Callable[..., WorkerProcess],
) -> None:
    job_id = _enqueue(platform, worker_jobs.LONG_SLEEP, seconds=60)
    worker = workers(
        settings,
        "sigterm",
        **FAST_QUEUE,
        worker_shutdown_grace_seconds=1.0,
        worker_handler_modules=["stockwright.app.worker.product_handlers", "worker_jobs"],
    )
    wait_for(lambda: _job(admin_conn, job_id)["status"] == "running", timeout=60, what="job running")
    wait_for(lambda: len(worker.job_children()) == 1, timeout=30, what="the job child process")
    signalled_at = time.monotonic()
    os.kill(worker.pid, signal.SIGTERM)  # what `docker stop` delivers (through tini) to the worker
    assert worker.wait(timeout=30) == 0
    stopped_after = time.monotonic() - signalled_at
    print(f"[reliability] SIGTERM: worker exited {stopped_after:.1f} s after the signal")
    assert stopped_after < 15  # grace 1 s + the child's terminate/join (at most 5 s) + the loop's poll
    assert worker.group_members() == []  # the 60 s child was killed, not orphaned
    job = _job(admin_conn, job_id)
    assert (job["status"], job["attempts"], job["locked_by"]) == ("queued", 0, None)
    output = worker.output()
    assert "stop requested" in output
    assert "job released for shutdown" in output
    admin_conn.execute("UPDATE jobs SET status = 'cancelled' WHERE id = %s", (job_id,))


def test_time_limit_kills_the_child_and_fails_the_job_without_retry(
    platform: Platform,
    settings: Settings,
    admin_conn: psycopg.Connection,
    workers: Callable[..., WorkerProcess],
) -> None:
    job_id = _enqueue(platform, worker_jobs.SLEEP, seconds=120)  # the kind's limit is 1 s
    worker = workers(
        settings,
        "timeout",
        **FAST_QUEUE,
        worker_handler_modules=["stockwright.app.worker.product_handlers", "worker_jobs"],
    )
    wait_for(lambda: _job(admin_conn, job_id)["status"] == "failed", timeout=60, what="job failed")
    job = _job(admin_conn, job_id)
    assert job["error"] == "timeout: exceeded 1 s wall-clock limit"
    assert job["attempts"] == 1  # a timeout is not retried even though max_attempts is 3
    wait_for(lambda: worker.job_children() == [], timeout=15, what="the child to be gone")
    os.kill(worker.pid, signal.SIGTERM)
    assert worker.wait(timeout=30) == 0
