"""How a claimed job's handler is executed.

``ProcessExecutor`` (production) runs each job in a fresh child process so a wall-clock limit can be
enforced by killing it, and a crashing or leaking handler cannot take the worker down. ``InlineExecutor``
runs the handler in the calling thread; it can neither enforce time limits nor stop an abandoned job, and
exists for development tooling and tests.
"""

from __future__ import annotations

import json
import logging
import multiprocessing
import threading
import time
import traceback
import uuid
from dataclasses import dataclass
from multiprocessing.connection import Connection
from multiprocessing.context import ForkContext, ForkServerContext, SpawnContext
from typing import Any, Protocol

from sqlalchemy.exc import DBAPIError

from stockwright.app.config import Settings
from stockwright.app.db import Database
from stockwright.app.logging import configure_logging
from stockwright.app.worker.queue import ClaimedJob, encode_result
from stockwright.app.worker.registry import (
    JobContext,
    PermanentJobError,
    handler_for,
    handler_ref,
    resolve_handler,
)

logger = logging.getLogger(__name__)

_KILL_GRACE_SECONDS = 5.0


@dataclass(frozen=True, slots=True)
class Succeeded:
    result: dict[str, Any] | None


@dataclass(frozen=True, slots=True)
class Failed:
    error: str
    retryable: bool


@dataclass(frozen=True, slots=True)
class TimedOut:
    seconds: float


@dataclass(frozen=True, slots=True)
class Released:
    """The worker is shutting down and handed the job back unfinished."""


@dataclass(frozen=True, slots=True)
class Abandoned:
    """The job was reaped while running (its heartbeat was lost), so the handler was stopped: the job now
    belongs to the queue again and any result would be discarded."""


Outcome = Succeeded | Failed | TimedOut | Released | Abandoned


class Executor(Protocol):
    def run(
        self, job: ClaimedJob, *, timeout_seconds: float, stop: threading.Event, abandon: threading.Event
    ) -> Outcome: ...


def _context(job: ClaimedJob, settings: Settings, database: Database) -> JobContext:
    return JobContext(
        job_id=job.id,
        org_id=job.org_id,
        kind=job.kind,
        payload=job.payload,
        attempt=job.attempts + 1,
        settings=settings,
        database=database,
    )


def _describe(exc: BaseException) -> str:
    """The job's ``error`` text, which members of the organisation can read (``GET /jobs/{id}``).

    For database errors only the server's primary message is kept: SQLAlchemy's text appends the SQL
    statement, and the driver's own text can add ``LINE n:`` excerpts of it, ``DETAIL`` (key values) and
    ``CONTEXT`` (function statements). The full traceback stays in the worker log
    (docs/security/ISSUES.md SEC-05).
    """
    if isinstance(exc, DBAPIError):
        orig = exc.orig
        primary = getattr(getattr(orig, "diag", None), "message_primary", None)
        message = primary if isinstance(primary, str) and primary else str(orig).split("\n", 1)[0]
        return f"{type(exc).__name__}: {type(orig).__name__}: {message}"[:2000]
    return f"{type(exc).__name__}: {exc}"[:2000]


class InlineExecutor:
    def __init__(self, settings: Settings, database: Database) -> None:
        self._settings = settings
        self._database = database

    def run(
        self, job: ClaimedJob, *, timeout_seconds: float, stop: threading.Event, abandon: threading.Event
    ) -> Outcome:
        handler = handler_for(job.kind)
        try:
            return Succeeded(encode_result(handler(_context(job, self._settings, self._database))))
        except PermanentJobError as exc:
            logger.warning("job failed permanently", extra={"job_id": str(job.id), "error": _describe(exc)})
            return Failed(_describe(exc), retryable=False)
        except Exception as exc:
            logger.exception("job handler raised", extra={"job_id": str(job.id), "kind": job.kind})
            return Failed(_describe(exc), retryable=True)


def settings_payload(settings: Settings) -> str:
    """Serialise settings, secrets included, for the child process (sent over a private pipe)."""
    return settings.model_dump_json(context={"reveal_secrets": True}, round_trip=True)


def _child_main(settings_json: str, ref: str, job_json: str, conn: Connection) -> None:
    settings = Settings.model_validate_json(settings_json)
    configure_logging(settings.log_level, json_output=settings.log_json)
    job_data = json.loads(job_json)
    database = Database.from_settings(settings, pool_size=1)
    try:
        job = ClaimedJob(
            id=uuid.UUID(job_data["id"]),
            org_id=uuid.UUID(job_data["org_id"]) if job_data["org_id"] is not None else None,
            kind=job_data["kind"],
            payload=job_data["payload"],
            attempts=job_data["attempts"],
            max_attempts=job_data["max_attempts"],
        )
        handler = resolve_handler(ref)
        result = encode_result(handler(_context(job, settings, database)))
        message: dict[str, Any] = {"status": "ok", "result": result}
    except PermanentJobError as exc:
        message = {"status": "error", "retryable": False, "error": _describe(exc)}
    except Exception as exc:
        logging.getLogger(__name__).error("job handler raised\n%s", traceback.format_exc())
        message = {"status": "error", "retryable": True, "error": _describe(exc)}
    finally:
        database.dispose()
    conn.send_bytes(json.dumps(message, default=str).encode())
    conn.close()


def _multiprocessing_context(method: str) -> SpawnContext | ForkServerContext | ForkContext:
    match method:
        case "fork":
            return multiprocessing.get_context("fork")
        case "forkserver":
            return multiprocessing.get_context("forkserver")
        case _:
            return multiprocessing.get_context("spawn")


class ProcessExecutor:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._settings_json = settings_payload(settings)
        self._mp = _multiprocessing_context(settings.worker_start_method)

    def run(
        self, job: ClaimedJob, *, timeout_seconds: float, stop: threading.Event, abandon: threading.Event
    ) -> Outcome:
        job_json = json.dumps(
            {
                "id": str(job.id),
                "org_id": str(job.org_id) if job.org_id else None,
                "kind": job.kind,
                "payload": job.payload,
                "attempts": job.attempts,
                "max_attempts": job.max_attempts,
            }
        )
        receiver, sender = self._mp.Pipe(duplex=False)
        process = self._mp.Process(
            target=_child_main,
            args=(self._settings_json, handler_ref(handler_for(job.kind)), job_json, sender),
            name=f"stockwright-job-{job.id}",
        )
        process.start()
        sender.close()
        try:
            return self._supervise(
                process, receiver, timeout_seconds=timeout_seconds, stop=stop, abandon=abandon
            )
        except EOFError:
            return Failed(f"job process exited with code {process.exitcode}", retryable=True)
        finally:
            receiver.close()
            if process.is_alive():
                self._kill(process)
            process.join(timeout=_KILL_GRACE_SECONDS)

    def _supervise(
        self,
        process: multiprocessing.process.BaseProcess,
        receiver: Connection,
        *,
        timeout_seconds: float,
        stop: threading.Event,
        abandon: threading.Event,
    ) -> Outcome:
        """Wait for the child's message while enforcing the time limit, shutdown grace and abandonment."""
        started = time.monotonic()
        stop_seen_at: float | None = None
        while True:
            # A child that exited may have written its message just before exiting.
            if receiver.poll(0.2) or (not process.is_alive() and receiver.poll(0)):
                return self._decode(receiver.recv_bytes(), process)
            if not process.is_alive():
                return Failed(f"job process exited with code {process.exitcode}", retryable=True)
            if abandon.is_set():
                self._kill(process)
                return Abandoned()
            now = time.monotonic()
            if now - started > timeout_seconds:
                self._kill(process)
                return TimedOut(timeout_seconds)
            if stop.is_set():
                stop_seen_at = stop_seen_at or now
                if now - stop_seen_at > self._settings.worker_shutdown_grace_seconds:
                    self._kill(process)
                    return Released()

    @staticmethod
    def _decode(raw: bytes, process: multiprocessing.process.BaseProcess) -> Outcome:
        process.join(timeout=_KILL_GRACE_SECONDS)
        message = json.loads(raw)
        if message["status"] == "ok":
            return Succeeded(message["result"])
        return Failed(message["error"], retryable=bool(message["retryable"]))

    @staticmethod
    def _kill(process: multiprocessing.process.BaseProcess) -> None:
        process.terminate()
        process.join(timeout=_KILL_GRACE_SECONDS)
        if process.is_alive():
            process.kill()
            process.join(timeout=_KILL_GRACE_SECONDS)
