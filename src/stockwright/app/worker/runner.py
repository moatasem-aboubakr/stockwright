"""The worker loop: claim, execute with heartbeats, record the outcome, reap stale jobs, stop on SIGTERM."""

from __future__ import annotations

import logging
import os
import signal
import socket
import threading
import time
import uuid
from types import FrameType

from sqlalchemy.exc import SQLAlchemyError

from stockwright.app.config import Settings
from stockwright.app.db import Database
from stockwright.app.services.jobs import job_kind
from stockwright.app.services.retention import run_retention
from stockwright.app.worker import queue
from stockwright.app.worker.executors import (
    Abandoned,
    Executor,
    Failed,
    Outcome,
    Released,
    Succeeded,
    TimedOut,
)
from stockwright.app.worker.queue import ClaimedJob
from stockwright.app.worker.registry import registered_kinds

logger = logging.getLogger(__name__)

# Upper bound of the worker loop's backoff while the database is unreachable.
_MAX_DATABASE_RETRY_SECONDS = 30.0


class _Heartbeat:
    """Background thread refreshing ``heartbeat_at`` while a job runs.

    ``lost`` is set once the job is no longer ours (the reaper re-queued it); the executor then stops the
    handler so the job never runs twice at once. A failed heartbeat write (database briefly unreachable) is
    retried on the next tick: only the reaper decides that a job is lost.
    """

    def __init__(self, database: Database, job_id: uuid.UUID, worker_id: str, interval: float) -> None:
        self._database = database
        self._job_id = job_id
        self._worker_id = worker_id
        self._interval = interval
        self._done = threading.Event()
        self._thread = threading.Thread(target=self._beat, name=f"heartbeat-{job_id}", daemon=True)
        self.lost = threading.Event()

    def _beat(self) -> None:
        while not self._done.wait(self._interval):
            try:
                owned = queue.heartbeat(self._database.engine, self._job_id, self._worker_id)
            except SQLAlchemyError as exc:
                logger.warning(
                    "heartbeat write failed; retrying",
                    extra={"job_id": str(self._job_id), "error": type(exc).__name__},
                )
                continue
            if not owned:
                self.lost.set()
                logger.warning("job ownership lost (reaped)", extra={"job_id": str(self._job_id)})
                return

    def __enter__(self) -> _Heartbeat:
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._done.set()
        self._thread.join()


class Worker:
    def __init__(
        self, settings: Settings, database: Database, executor: Executor, *, worker_id: str | None = None
    ) -> None:
        self.settings = settings
        self.database = database
        self.executor = executor
        self.worker_id = worker_id or f"{socket.gethostname()}:{os.getpid()}:{uuid.uuid4().hex[:6]}"
        self.stop_event = threading.Event()
        self._last_maintenance = 0.0
        self._last_retention: float | None = None

    def request_stop(self) -> None:
        self.stop_event.set()

    def run_once(self) -> bool:
        """Claim and process at most one job; returns whether a job was claimed."""
        job = queue.claim(self.database.engine, self.worker_id, registered_kinds())
        if job is None:
            return False
        spec = job_kind(job.kind)
        logger.info(
            "job started", extra={"job_id": str(job.id), "kind": job.kind, "attempt": job.attempts + 1}
        )
        started = time.monotonic()
        with _Heartbeat(self.database, job.id, self.worker_id, self.settings.job_heartbeat_seconds) as beat:
            outcome = self.executor.run(
                job, timeout_seconds=spec.timeout_seconds, stop=self.stop_event, abandon=beat.lost
            )
        self._record(job, outcome, time.monotonic() - started)
        return True

    def _record(self, job: ClaimedJob, outcome: Outcome, elapsed: float) -> None:
        engine = self.database.engine
        fields = {"job_id": str(job.id), "kind": job.kind, "seconds": round(elapsed, 3)}
        match outcome:
            case Succeeded(result):
                owned = queue.succeed(engine, job.id, self.worker_id, result)
                logger.info("job succeeded", extra=fields)
            case Failed(error, retryable):
                status = queue.fail(
                    engine,
                    job.id,
                    self.worker_id,
                    error,
                    retryable=retryable,
                    backoff_seconds=self.settings.job_backoff_base_seconds,
                )
                owned = status is not None
                logger.warning("job attempt failed", extra={**fields, "error": error, "status": status})
            case TimedOut(seconds):
                status = queue.fail(
                    engine,
                    job.id,
                    self.worker_id,
                    f"timeout: exceeded {seconds:g} s wall-clock limit",
                    retryable=False,
                    backoff_seconds=self.settings.job_backoff_base_seconds,
                )
                owned = status is not None
                logger.error("job timed out", extra=fields)
            case Released():
                owned = queue.release(engine, job.id, self.worker_id)
                logger.info("job released for shutdown", extra=fields)
            case Abandoned():
                # The reaper already re-queued (or failed) the job; there is nothing of ours to record.
                owned = False
        if not owned:
            logger.warning("job outcome discarded: no longer owned by this worker", extra=fields)

    def maintenance(self) -> None:
        reaped = queue.reap(
            self.database.engine,
            stale_seconds=self.settings.job_stale_seconds,
            backoff_seconds=self.settings.job_backoff_base_seconds,
        )
        if reaped:
            logger.warning("re-queued stale jobs", extra={"job_ids": [str(j) for j in reaped]})
        self.retention()

    def retention(self, *, force: bool = False) -> None:
        """Apply the retention policy (services/retention.py) once per ``RETENTION_INTERVAL_SECONDS``.

        A failure is logged and retried at the next interval; it never stops the worker from processing jobs.
        """
        now = time.monotonic()
        due = (
            self._last_retention is None
            or now - self._last_retention >= self.settings.retention_interval_seconds
        )
        if not (force or due):
            return
        self._last_retention = now
        try:
            report = run_retention(self.database, self.settings)
        except Exception as exc:
            # The class name only: database exception text can carry statement parameters.
            logger.warning("retention run failed", extra={"error": type(exc).__name__})
            return
        logger.info("retention run", extra={"retention": report})

    def run_forever(self, *, install_signal_handlers: bool = True) -> None:
        if install_signal_handlers:
            signal.signal(signal.SIGTERM, self._on_signal)
            signal.signal(signal.SIGINT, self._on_signal)
        logger.info("worker started", extra={"worker_id": self.worker_id, "kinds": registered_kinds()})
        maintenance_interval = self.settings.job_stale_seconds / 2
        failures = 0
        while not self.stop_event.is_set():
            try:
                if time.monotonic() - self._last_maintenance >= maintenance_interval:
                    self.maintenance()
                    self._last_maintenance = time.monotonic()
                claimed = self.run_once()
            except SQLAlchemyError as exc:
                # The database is unreachable (restart, failover, network): keep the process and retry with
                # a capped exponential backoff. A job whose outcome could not be recorded stays `running`
                # under this worker's id until the reaper re-queues it; handlers are idempotent.
                failures += 1
                delay = min(
                    self.settings.worker_poll_interval_seconds * 2 ** min(failures, 6),
                    _MAX_DATABASE_RETRY_SECONDS,
                )
                logger.warning(
                    "database unavailable; worker retrying",
                    extra={"error": type(exc).__name__, "failures": failures, "retry_in_seconds": delay},
                )
                self.stop_event.wait(delay)
                continue
            failures = 0
            if not claimed:
                self.stop_event.wait(self.settings.worker_poll_interval_seconds)
        logger.info("worker stopped", extra={"worker_id": self.worker_id})

    def _on_signal(self, signum: int, frame: FrameType | None) -> None:
        logger.info("stop requested", extra={"signal": signal.Signals(signum).name})
        self.request_stop()
