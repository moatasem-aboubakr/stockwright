"""Job kinds and enqueueing (ARCHITECTURE §6). The worker package executes them."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from stockwright.app.errors import not_found
from stockwright.app.models import Job, JobStatus


@dataclass(frozen=True, slots=True)
class JobKind:
    name: str
    heavy: bool
    timeout_seconds: float
    max_attempts: int


_KINDS: dict[str, JobKind] = {}


def register_job_kind(kind: JobKind) -> None:
    """Declare a job kind. Enqueueing needs only this metadata, never the handler code."""
    existing = _KINDS.get(kind.name)
    if existing is not None and existing != kind:
        raise ValueError(f"job kind {kind.name!r} is already registered with different settings")
    _KINDS[kind.name] = kind


def job_kind(name: str) -> JobKind:
    try:
        return _KINDS[name]
    except KeyError:
        raise LookupError(f"unknown job kind {name!r}") from None


# The contract's kinds. Heavy kinds run at most one at a time per organisation.
for _kind in (
    JobKind("send_email", heavy=False, timeout_seconds=60, max_attempts=5),
    JobKind("export_org", heavy=False, timeout_seconds=1800, max_attempts=3),
    JobKind("delete_org", heavy=False, timeout_seconds=1800, max_attempts=5),
    JobKind("cancel_orphaned_subscription", heavy=False, timeout_seconds=120, max_attempts=5),
    JobKind("ingest_upload", heavy=False, timeout_seconds=1800, max_attempts=3),
    JobKind("rebuild_demand", heavy=False, timeout_seconds=1800, max_attempts=3),
    JobKind("backtest", heavy=True, timeout_seconds=6 * 3600, max_attempts=2),
    JobKind("forecast", heavy=True, timeout_seconds=2 * 3600, max_attempts=2),
    JobKind("weekly_cycle", heavy=True, timeout_seconds=6 * 3600, max_attempts=2),
):
    register_job_kind(_kind)


def enqueue(
    db: Session,
    kind: str,
    *,
    org_id: uuid.UUID | None,
    payload: dict[str, Any],
    created_by: uuid.UUID | None = None,
    idempotency_key: str | None = None,
    run_after: datetime | None = None,
) -> Job:
    """Insert a queued job in the caller's transaction (it becomes visible to workers on commit).

    With an ``idempotency_key`` (and an organisation), a repeated submission returns the original job.
    """
    spec = job_kind(kind)
    values: dict[str, Any] = {
        "id": uuid.uuid4(),
        "org_id": org_id,
        "kind": kind,
        "heavy": spec.heavy,
        "payload": payload,
        "max_attempts": spec.max_attempts,
        "created_by": created_by,
        "idempotency_key": idempotency_key,
    }
    if run_after is not None:
        values["run_after"] = run_after
    statement = insert(Job).values(**values)
    if idempotency_key is not None and org_id is not None:
        statement = statement.on_conflict_do_nothing(index_elements=["org_id", "idempotency_key"])
    inserted = db.execute(statement.returning(Job.id)).scalar_one_or_none()
    if inserted is None:
        return db.scalars(
            select(Job).where(Job.org_id == org_id, Job.idempotency_key == idempotency_key)
        ).one()
    return db.get_one(Job, inserted)


def get_org_job(db: Session, org_id: uuid.UUID, job_id: uuid.UUID) -> Job:
    job = db.scalars(select(Job).where(Job.id == job_id, Job.org_id == org_id)).one_or_none()
    if job is None:
        raise not_found("job")
    return job


def active_job(db: Session, org_id: uuid.UUID, kind: str) -> Job | None:
    return db.scalars(
        select(Job)
        .where(
            Job.org_id == org_id,
            Job.kind == kind,
            Job.status.in_([JobStatus.QUEUED.value, JobStatus.RUNNING.value]),
        )
        .order_by(Job.created_at.desc())
        .limit(1)
    ).one_or_none()
