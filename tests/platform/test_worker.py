"""The job queue and worker: exclusive claims, heartbeats and reaping, retries with backoff, child-process
time limits, one heavy job per organisation, graceful shutdown."""

from __future__ import annotations

import os
import signal
import threading
import time
import uuid
from collections.abc import Iterator
from datetime import timedelta
from typing import TYPE_CHECKING

import psycopg
import pytest
import worker_jobs
from platform_support import run_jobs
from sqlalchemy import Engine
from sqlalchemy.exc import OperationalError

from stockwright.app.config import Settings
from stockwright.app.context import Platform
from stockwright.app.services.jobs import enqueue
from stockwright.app.worker import queue
from stockwright.app.worker.executors import InlineExecutor, ProcessExecutor, Released
from stockwright.app.worker.registry import handler_for, register
from stockwright.app.worker.runner import Worker

if TYPE_CHECKING:
    from db_support import TestDatabase


def _enqueue(
    platform: Platform, kind: str, *, org_id: uuid.UUID | None = None, **payload: object
) -> uuid.UUID:
    with platform.database.transaction() as db:
        return enqueue(db, kind, org_id=org_id, payload=dict(payload)).id


def _job(conn: psycopg.Connection, job_id: uuid.UUID) -> dict[str, object]:
    cursor = conn.execute(
        "SELECT status, attempts, error, result, locked_by, run_after - now() AS delay "
        "FROM jobs WHERE id = %s",
        (job_id,),
    )
    row = cursor.fetchone()
    assert row is not None
    return dict(zip([c.name for c in cursor.description or []], row, strict=True))


def _make_due(conn: psycopg.Connection, job_id: uuid.UUID) -> None:
    conn.execute("UPDATE jobs SET run_after = now() - interval '1 second' WHERE id = %s", (job_id,))


@pytest.fixture
def inline_worker(platform: Platform) -> Worker:
    return Worker(platform.settings, platform.database, InlineExecutor(platform.settings, platform.database))


@pytest.fixture
def orgs(owner_conn: psycopg.Connection) -> Iterator[tuple[uuid.UUID, uuid.UUID]]:
    ids = (uuid.uuid4(), uuid.uuid4())
    for org_id in ids:
        owner_conn.execute(
            "INSERT INTO organizations (id, name, slug) VALUES (%s, 'Q', %s)",
            (org_id, f"q-{org_id.hex[:12]}"),
        )
    yield ids
    owner_conn.execute("DELETE FROM organizations WHERE id = ANY(%s)", (list(ids),))


def test_concurrent_workers_never_claim_the_same_job(platform: Platform) -> None:
    expected = {_enqueue(platform, worker_jobs.ECHO, n=i) for i in range(40)}
    claimed: list[uuid.UUID] = []
    lock = threading.Lock()
    start = threading.Barrier(4)

    def drain(worker_id: str) -> None:
        start.wait()
        while (job := queue.claim(platform.database.engine, worker_id, [worker_jobs.ECHO])) is not None:
            with lock:
                claimed.append(job.id)

    threads = [threading.Thread(target=drain, args=(f"w{i}",)) for i in range(4)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert len(claimed) == len(set(claimed)) == len(expected)
    assert set(claimed) == expected


def test_only_registered_kinds_are_claimed(platform: Platform) -> None:
    job_id = _enqueue(platform, worker_jobs.ECHO)
    assert queue.claim(platform.database.engine, "w", [worker_jobs.SLEEP]) is None
    claimed = queue.claim(platform.database.engine, "w", [worker_jobs.ECHO])
    assert claimed is not None
    assert claimed.id == job_id


def test_successful_job_records_result(
    platform: Platform, inline_worker: Worker, owner_conn: psycopg.Connection
) -> None:
    job_id = _enqueue(platform, worker_jobs.ECHO, hello="world")
    assert inline_worker.run_once() is True
    job = _job(owner_conn, job_id)
    assert job["status"] == "succeeded"
    assert job["locked_by"] is None
    assert job["result"] == {"payload": {"hello": "world"}, "attempt": 1, "pid": os.getpid()}
    assert inline_worker.run_once() is False


def test_failures_retry_with_exponential_backoff_then_fail(
    platform: Platform, inline_worker: Worker, owner_conn: psycopg.Connection, settings: Settings
) -> None:
    job_id = _enqueue(platform, worker_jobs.FLAKY)
    base = settings.job_backoff_base_seconds
    for attempt, delay in ((1, base), (2, base * 2)):
        assert inline_worker.run_once()
        job = _job(owner_conn, job_id)
        assert (job["status"], job["attempts"], job["error"]) == ("queued", attempt, "RuntimeError: boom")
        assert isinstance(job["delay"], timedelta)
        assert timedelta(seconds=delay - 5) < job["delay"] <= timedelta(seconds=delay)
        assert inline_worker.run_once() is False  # not due yet
        _make_due(owner_conn, job_id)
    assert inline_worker.run_once()
    job = _job(owner_conn, job_id)
    assert (job["status"], job["attempts"]) == ("failed", 3)


def test_permanent_errors_are_not_retried(
    platform: Platform, inline_worker: Worker, owner_conn: psycopg.Connection
) -> None:
    job_id = _enqueue(platform, worker_jobs.PERMANENT)
    inline_worker.run_once()
    job = _job(owner_conn, job_id)
    assert (job["status"], job["attempts"], job["error"]) == (
        "failed",
        1,
        "PermanentJobError: cannot ever succeed",
    )


def test_reaper_requeues_stale_jobs_then_fails_them(
    platform: Platform, owner_conn: psycopg.Connection
) -> None:
    engine = platform.database.engine
    job_id = _enqueue(platform, worker_jobs.ECHO)  # max_attempts = 2
    assert queue.claim(engine, "crashed", [worker_jobs.ECHO]) is not None
    assert queue.reap(engine, stale_seconds=120, backoff_seconds=30) == []  # heartbeat is fresh

    owner_conn.execute("UPDATE jobs SET heartbeat_at = now() - interval '3 minutes' WHERE id = %s", (job_id,))
    assert queue.reap(engine, stale_seconds=120, backoff_seconds=30) == [job_id]
    job = _job(owner_conn, job_id)
    assert (job["status"], job["attempts"], job["locked_by"]) == ("queued", 1, None)
    assert timedelta(seconds=25) < job["delay"] <= timedelta(seconds=30)  # type: ignore[operator]

    _make_due(owner_conn, job_id)
    assert queue.claim(engine, "crashed-again", [worker_jobs.ECHO]) is not None
    owner_conn.execute("UPDATE jobs SET heartbeat_at = now() - interval '3 minutes' WHERE id = %s", (job_id,))
    assert queue.reap(engine, stale_seconds=120, backoff_seconds=30) == [job_id]
    job = _job(owner_conn, job_id)
    assert (job["status"], job["attempts"], job["error"]) == ("failed", 2, "worker heartbeat lost")


def test_a_reaped_job_cannot_be_completed_by_its_old_worker(
    platform: Platform, owner_conn: psycopg.Connection
) -> None:
    engine = platform.database.engine
    job_id = _enqueue(platform, worker_jobs.ECHO)
    queue.claim(engine, "slow", [worker_jobs.ECHO])
    owner_conn.execute("UPDATE jobs SET heartbeat_at = now() - interval '3 minutes' WHERE id = %s", (job_id,))
    queue.reap(engine, stale_seconds=120, backoff_seconds=0)
    assert queue.claim(engine, "fresh", [worker_jobs.ECHO]) is not None
    assert queue.heartbeat(engine, job_id, "slow") is False
    assert queue.succeed(engine, job_id, "slow", {"late": True}) is False
    assert queue.succeed(engine, job_id, "fresh", {"ok": True}) is True
    assert _job(owner_conn, job_id)["result"] == {"ok": True}


def test_one_heavy_job_per_org_at_a_time(
    platform: Platform, orgs: tuple[uuid.UUID, uuid.UUID], owner_conn: psycopg.Connection
) -> None:
    engine = platform.database.engine
    org_a, org_b = orgs
    a1 = _enqueue(platform, worker_jobs.HEAVY, org_id=org_a)
    a2 = _enqueue(platform, worker_jobs.HEAVY, org_id=org_a)
    b1 = _enqueue(platform, worker_jobs.HEAVY, org_id=org_b)
    light = _enqueue(platform, worker_jobs.ECHO, org_id=org_a)
    kinds = [worker_jobs.HEAVY, worker_jobs.ECHO]
    first = queue.claim(engine, "w1", kinds)
    second = queue.claim(engine, "w2", kinds)
    third = queue.claim(engine, "w3", kinds)
    assert [j.id for j in (first, second, third) if j] == [a1, b1, light]
    assert queue.claim(engine, "w4", kinds) is None  # a2 waits for a1
    queue.succeed(engine, a1, "w1", None)
    fourth = queue.claim(engine, "w4", kinds)
    assert fourth is not None
    assert fourth.id == a2
    # The invariant is enforced by the database (partial unique index), not only by the claim query.
    with pytest.raises(psycopg.errors.UniqueViolation):
        owner_conn.execute(
            "INSERT INTO jobs (org_id, kind, heavy, status) VALUES (%s, %s, true, 'running')",
            (org_a, worker_jobs.HEAVY),
        )


def test_idempotency_key_returns_the_original_job(
    platform: Platform, orgs: tuple[uuid.UUID, uuid.UUID]
) -> None:
    org_a, org_b = orgs
    with platform.database.transaction() as db:
        first = enqueue(db, worker_jobs.ECHO, org_id=org_a, payload={"n": 1}, idempotency_key="upload-123").id
        again = enqueue(db, worker_jobs.ECHO, org_id=org_a, payload={"n": 2}, idempotency_key="upload-123")
        other_org = enqueue(
            db, worker_jobs.ECHO, org_id=org_b, payload={"n": 3}, idempotency_key="upload-123"
        ).id
    assert again.id == first
    assert again.payload == {"n": 1}
    assert other_org != first


def test_handlers_must_be_module_level_and_kinds_declared() -> None:
    def local(ctx: object) -> None:
        return None

    with pytest.raises(ValueError, match="module-level"):
        register(worker_jobs.ECHO, local)  # type: ignore[arg-type]
    with pytest.raises(LookupError):
        register("not_a_kind", worker_jobs.echo)
    with pytest.raises(ValueError, match="already registered"):
        register(worker_jobs.ECHO, worker_jobs.sleep)
    assert handler_for(worker_jobs.ECHO) is worker_jobs.echo


def test_child_process_runs_the_handler(platform: Platform, owner_conn: psycopg.Connection) -> None:
    worker = Worker(platform.settings, platform.database, ProcessExecutor(platform.settings))
    job_id = _enqueue(platform, worker_jobs.ECHO, via="child")
    assert worker.run_once()
    job = _job(owner_conn, job_id)
    assert job["status"] == "succeeded"
    result = job["result"]
    assert isinstance(result, dict)
    assert result["payload"] == {"via": "child"}
    assert result["pid"] != os.getpid()


def test_child_process_context_carries_uuid_ids(
    platform: Platform, orgs: tuple[uuid.UUID, uuid.UUID], owner_conn: psycopg.Connection
) -> None:
    worker = Worker(platform.settings, platform.database, ProcessExecutor(platform.settings))
    job_id = _enqueue(platform, worker_jobs.CONTEXT_TYPES, org_id=orgs[0])
    assert worker.run_once()
    job = _job(owner_conn, job_id)
    assert job["status"] == "succeeded"
    assert job["result"] == {"job_id": "UUID", "org_id": "UUID", "ids_are_uuids": True}


def test_a_job_reaped_while_running_is_stopped_in_its_old_worker(
    platform: Platform, orgs: tuple[uuid.UUID, uuid.UUID], owner_conn: psycopg.Connection
) -> None:
    fast = platform.settings.model_copy(update={"job_heartbeat_seconds": 0.1})
    worker = Worker(fast, platform.database, ProcessExecutor(fast), worker_id="presumed-dead")
    job_id = _enqueue(platform, worker_jobs.LONG_SLEEP, org_id=orgs[0], seconds=60)
    reaped: list[uuid.UUID] = []

    def reap_once_running() -> None:
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline and not reaped:
            row = owner_conn.execute("SELECT status FROM jobs WHERE id = %s", (job_id,)).fetchone()
            if row == ("running",):
                # The reaper of another worker decides this one is dead (stale threshold of zero).
                reaped.extend(queue.reap(platform.database.engine, stale_seconds=0.0, backoff_seconds=0.0))
            time.sleep(0.05)

    reaper = threading.Thread(target=reap_once_running)
    reaper.start()
    started = time.monotonic()
    try:
        assert worker.run_once()
    finally:
        reaper.join()
    assert reaped == [job_id]
    # The 60 s handler was killed once the heartbeat reported the lost ownership, so the heavy job does not
    # keep running beside its re-queued copy.
    assert time.monotonic() - started < 20
    job = _job(owner_conn, job_id)
    assert (job["status"], job["attempts"], job["locked_by"]) == ("queued", 1, None)


def test_heartbeat_survives_a_transient_database_error(
    platform: Platform, owner_conn: psycopg.Connection, monkeypatch: pytest.MonkeyPatch
) -> None:
    real_heartbeat = queue.heartbeat
    calls: list[str] = []

    def flaky_heartbeat(engine: Engine, job_id: uuid.UUID, worker_id: str) -> bool:
        calls.append(worker_id)
        if len(calls) == 1:
            raise OperationalError("UPDATE jobs", {}, ConnectionResetError("server closed the connection"))
        return real_heartbeat(engine, job_id, worker_id)

    monkeypatch.setattr(queue, "heartbeat", flaky_heartbeat)
    fast = platform.settings.model_copy(update={"job_heartbeat_seconds": 0.05})
    worker = Worker(fast, platform.database, InlineExecutor(fast, platform.database))
    job_id = _enqueue(platform, worker_jobs.SLEEP, seconds=0.6)
    assert worker.run_once()
    assert len(calls) >= 3  # the thread kept beating after the failed write
    assert _job(owner_conn, job_id)["status"] == "succeeded"


def test_wall_clock_limit_kills_the_child(platform: Platform, owner_conn: psycopg.Connection) -> None:
    worker = Worker(platform.settings, platform.database, ProcessExecutor(platform.settings))
    job_id = _enqueue(platform, worker_jobs.SLEEP, seconds=60)  # limit for this kind: 1 s
    started = time.monotonic()
    assert worker.run_once()
    assert time.monotonic() - started < 30
    job = _job(owner_conn, job_id)
    assert job["status"] == "failed"  # timeouts are not retried
    assert job["error"] == "timeout: exceeded 1 s wall-clock limit"


def test_stop_request_releases_the_running_job(
    platform: Platform, settings: Settings, owner_conn: psycopg.Connection
) -> None:
    impatient = settings.model_copy(update={"worker_shutdown_grace_seconds": 0.0})
    executor = ProcessExecutor(impatient)
    job_id = _enqueue(platform, worker_jobs.SLEEP, seconds=0.9)
    claimed = queue.claim(platform.database.engine, "stopping", [worker_jobs.SLEEP])
    assert claimed is not None
    stop = threading.Event()
    stop.set()
    assert executor.run(claimed, timeout_seconds=30, stop=stop, abandon=threading.Event()) == Released()
    assert queue.release(platform.database.engine, job_id, "stopping")
    job = _job(owner_conn, job_id)
    assert (job["status"], job["attempts"], job["locked_by"]) == ("queued", 0, None)


def test_platform_handlers_fail_permanently_on_bad_input(
    platform: Platform, owner_conn: psycopg.Connection, orgs: tuple[uuid.UUID, uuid.UUID]
) -> None:
    unknown_template = _enqueue(platform, "send_email", template="nope")
    with platform.database.transaction() as db:
        live_org = enqueue(db, "delete_org", org_id=None, payload={"org_id": str(orgs[0])}).id
    run_jobs(platform)
    assert _job(owner_conn, unknown_template)["status"] == "failed"
    job = _job(owner_conn, live_org)
    assert job["status"] == "failed"
    assert "has not been scheduled for deletion" in str(job["error"])
    assert owner_conn.execute("SELECT count(*) FROM organizations WHERE id = %s", (orgs[0],)).fetchone() == (
        1,
    )


def test_sigterm_stops_the_loop_after_the_current_job(
    platform: Platform, database: TestDatabase, owner_conn: psycopg.Connection
) -> None:
    worker = Worker(
        platform.settings, platform.database, InlineExecutor(platform.settings, platform.database)
    )
    job_id = _enqueue(platform, worker_jobs.SLEEP, seconds=0.5)

    def terminate_once_running() -> None:
        with psycopg.connect(database.owner_url, autocommit=True) as conn:
            deadline = time.monotonic() + 10
            while time.monotonic() < deadline:
                row = conn.execute("SELECT status FROM jobs WHERE id = %s", (job_id,)).fetchone()
                if row == ("running",):
                    break
                time.sleep(0.02)
        os.kill(os.getpid(), signal.SIGTERM)

    previous = {sig: signal.getsignal(sig) for sig in (signal.SIGTERM, signal.SIGINT)}
    killer = threading.Thread(target=terminate_once_running)
    try:
        killer.start()
        started = time.monotonic()
        worker.run_forever()  # returns once SIGTERM has been handled
        assert time.monotonic() - started < 15
    finally:
        killer.join()
        for sig, handler in previous.items():
            signal.signal(sig, handler)
    assert worker.stop_event.is_set()
    assert _job(owner_conn, job_id)["status"] == "succeeded"  # the in-flight job was finished, not dropped
