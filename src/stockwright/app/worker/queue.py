"""Queue state transitions (ARCHITECTURE §6). Every transition of a running job is conditional on the worker
still owning it (``locked_by``), so a job reaped and re-claimed elsewhere is never overwritten."""

from __future__ import annotations

import json
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Engine, bindparam, text
from sqlalchemy.dialects.postgresql import ARRAY, JSONB
from sqlalchemy.exc import IntegrityError
from sqlalchemy.types import Text

_CLAIM = text(
    """
    UPDATE jobs
       SET status = 'running', locked_by = :worker, heartbeat_at = now(), started_at = now(),
           updated_at = now()
     WHERE id = (
            SELECT j.id
              FROM jobs j
             WHERE j.status = 'queued'
               AND j.run_after <= now()
               AND j.kind = ANY(:kinds)
               AND (NOT j.heavy OR j.org_id IS NULL OR NOT EXISTS (
                        SELECT 1 FROM jobs r WHERE r.org_id = j.org_id AND r.heavy AND r.status = 'running'))
             ORDER BY j.run_after, j.created_at
             FOR UPDATE SKIP LOCKED
             LIMIT 1)
    RETURNING id, org_id, kind, payload, attempts, max_attempts
    """
).bindparams(bindparam("kinds", type_=ARRAY(Text)))

_HEARTBEAT = text(
    "UPDATE jobs SET heartbeat_at = now() WHERE id = :id AND locked_by = :worker AND status = 'running'"
)

_SUCCEED = text(
    """
    UPDATE jobs SET status = 'succeeded', result = :result, error = NULL, locked_by = NULL,
                    heartbeat_at = NULL, finished_at = now(), updated_at = now()
     WHERE id = :id AND locked_by = :worker AND status = 'running'
    """
).bindparams(bindparam("result", type_=JSONB))

# Retry with exponential backoff (base * 2^attempts) until max_attempts, then fail.
_FAIL = text(
    """
    UPDATE jobs
       SET attempts = attempts + 1,
           status = CASE WHEN :retryable AND attempts + 1 < max_attempts THEN 'queued' ELSE 'failed' END,
           run_after = CASE WHEN :retryable AND attempts + 1 < max_attempts
                            THEN now() + make_interval(secs => :backoff * power(2, attempts))
                            ELSE run_after END,
           finished_at = CASE WHEN :retryable AND attempts + 1 < max_attempts THEN NULL ELSE now() END,
           error = :error, locked_by = NULL, heartbeat_at = NULL, updated_at = now()
     WHERE id = :id AND locked_by = :worker AND status = 'running'
    RETURNING status
    """
)

_RELEASE = text(
    """
    UPDATE jobs SET status = 'queued', locked_by = NULL, heartbeat_at = NULL, started_at = NULL,
                    updated_at = now()
     WHERE id = :id AND locked_by = :worker AND status = 'running'
    """
)

_REAP = text(
    """
    UPDATE jobs
       SET attempts = attempts + 1,
           status = CASE WHEN attempts + 1 < max_attempts THEN 'queued' ELSE 'failed' END,
           run_after = CASE WHEN attempts + 1 < max_attempts
                            THEN now() + make_interval(secs => :backoff * power(2, attempts))
                            ELSE run_after END,
           finished_at = CASE WHEN attempts + 1 < max_attempts THEN NULL ELSE now() END,
           error = 'worker heartbeat lost', locked_by = NULL, heartbeat_at = NULL, updated_at = now()
     WHERE status = 'running' AND heartbeat_at < now() - make_interval(secs => :stale)
    RETURNING id
    """
)


@dataclass(frozen=True, slots=True)
class ClaimedJob:
    id: uuid.UUID
    org_id: uuid.UUID | None
    kind: str
    payload: dict[str, Any]
    attempts: int
    max_attempts: int


def claim(engine: Engine, worker_id: str, kinds: list[str]) -> ClaimedJob | None:
    try:
        with engine.begin() as conn:
            row = conn.execute(_CLAIM, {"worker": worker_id, "kinds": kinds}).mappings().one_or_none()
    except IntegrityError:
        # Another worker started a heavy job for the same organisation concurrently (unique partial index).
        return None
    if row is None:
        return None
    return ClaimedJob(
        id=row["id"],
        org_id=row["org_id"],
        kind=row["kind"],
        payload=dict(row["payload"]),
        attempts=row["attempts"],
        max_attempts=row["max_attempts"],
    )


def heartbeat(engine: Engine, job_id: uuid.UUID, worker_id: str) -> bool:
    """Returns False when the job is no longer ours (it was reaped)."""
    with engine.begin() as conn:
        return conn.execute(_HEARTBEAT, {"id": job_id, "worker": worker_id}).rowcount == 1


def succeed(engine: Engine, job_id: uuid.UUID, worker_id: str, result: dict[str, Any] | None) -> bool:
    with engine.begin() as conn:
        return conn.execute(_SUCCEED, {"id": job_id, "worker": worker_id, "result": result}).rowcount == 1


def fail(
    engine: Engine, job_id: uuid.UUID, worker_id: str, error: str, *, retryable: bool, backoff_seconds: float
) -> str | None:
    """Record a failed attempt; returns the new status (``queued`` = retry, ``failed``), None if lost."""
    with engine.begin() as conn:
        return conn.execute(
            _FAIL,
            {
                "id": job_id,
                "worker": worker_id,
                "error": error[:4000],
                "retryable": retryable,
                "backoff": backoff_seconds,
            },
        ).scalar_one_or_none()


def release(engine: Engine, job_id: uuid.UUID, worker_id: str) -> bool:
    """Hand a job back to the queue without counting an attempt (graceful shutdown)."""
    with engine.begin() as conn:
        return conn.execute(_RELEASE, {"id": job_id, "worker": worker_id}).rowcount == 1


def reap(engine: Engine, *, stale_seconds: float, backoff_seconds: float) -> list[uuid.UUID]:
    """Re-queue (or fail) running jobs whose worker stopped heartbeating."""
    with engine.begin() as conn:
        return list(conn.execute(_REAP, {"stale": stale_seconds, "backoff": backoff_seconds}).scalars())


def encode_result(result: object) -> dict[str, Any] | None:
    """Normalise a handler's return value to a JSON object (round-tripped to fail early on bad types)."""
    if result is None:
        return None
    if not isinstance(result, Mapping):
        raise TypeError("job handlers must return a mapping or None")
    decoded: dict[str, Any] = json.loads(json.dumps(dict(result), default=str))
    return decoded
