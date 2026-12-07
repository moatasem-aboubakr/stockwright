"""Data retention policy, applied by worker maintenance (docs/privacy/PRIVACY_REVIEW.md §5).

Each rule is idempotent and works in batches: one short transaction per ``RETENTION_BATCH_SIZE`` rows, at most
``RETENTION_MAX_BATCHES`` per rule per run, so a backlog is worked down over several runs and no statement
holds row locks for long or approaches the statement timeout. Rows already locked by someone else are skipped
(``SKIP LOCKED``) and picked up by a later run. A failing rule is logged and does not stop the others.

Tenant tables are only ever touched inside ``Database.tenant_tx`` (row-level security stays in force).
"""

from __future__ import annotations

import logging
import re
import uuid
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import datetime, timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import Column, and_, delete, func, or_, select, text
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from stockwright.app.config import Settings
from stockwright.app.db import Database, utcnow
from stockwright.app.models import (
    TENANT_TABLE_NAMES,
    Base,
    Job,
    JobStatus,
    OneTimeToken,
    Organization,
    QuarantineRow,
    Upload,
    UploadStatus,
    UserSession,
)
from stockwright.app.storage import org_root

logger = logging.getLogger(__name__)

# Session-level advisory lock: one retention run at a time across all workers.
RETENTION_LOCK_ID = 7_202_613
TERMINAL_JOB_STATUSES = (JobStatus.SUCCEEDED.value, JobStatus.FAILED.value, JobStatus.CANCELLED.value)
_TERMINAL_UPLOAD_STATUSES = (UploadStatus.ACCEPTED.value, UploadStatus.REJECTED.value)
# Mirrors services.emails.redact_addresses for text written before that redaction existed (POSIX ARE syntax).
# PostgreSQL's engine does not backtrack, so the lookbehind only keeps the two patterns identical.
_SQL_ADDRESS_PATTERN = "(?<![^[:space:]@<>()\"',;])[^[:space:]@<>()\"',;]+@[^[:space:]@<>()\"',;]+"
_SHA256_NAME = re.compile(r"^[0-9a-f]{64}$")

_REDACT_EMAIL_JOBS = text(
    """
    UPDATE jobs SET
        payload = jsonb_build_object('template', payload -> 'template', 'redacted_at', CAST(:now AS text)),
        error = regexp_replace(error, :pattern, '[address]', 'g')
     WHERE id IN (
        SELECT id FROM jobs
         WHERE kind = 'send_email'
           AND status IN ('succeeded', 'failed', 'cancelled')
           AND coalesce(finished_at, updated_at) < :cutoff
           AND NOT (payload ? 'redacted_at')
         ORDER BY id
         LIMIT :limit
           FOR UPDATE SKIP LOCKED
    )
    """
)
_FORGET_USER_EMAIL_JOBS = text(
    """
    UPDATE jobs SET
        payload = jsonb_build_object('template', payload -> 'template', 'redacted_at', CAST(:now AS text)),
        error = CASE WHEN status = 'queued' THEN 'cancelled: account deleted'
                     ELSE regexp_replace(error, :pattern, '[address]', 'g') END,
        finished_at = CASE WHEN status = 'queued' THEN CAST(:now AS timestamptz) ELSE finished_at END,
        status = CASE WHEN status = 'queued' THEN 'cancelled' ELSE status END,
        updated_at = CASE WHEN status = 'queued' THEN CAST(:now AS timestamptz) ELSE updated_at END
     WHERE kind = 'send_email'
       AND status <> 'running'
       AND (payload ->> 'user_id' = :user_id OR lower(payload ->> 'email') = lower(:email))
    """
)
_PRUNE_RATE_LIMITS = text(
    """
    DELETE FROM rate_limits WHERE key IN (
        SELECT key FROM rate_limits WHERE updated_at < :cutoff
         ORDER BY key LIMIT :limit FOR UPDATE SKIP LOCKED
    )
    """
)
_REDACT_BILLING_EVENTS = text(
    """
    UPDATE billing_events SET payload = jsonb_strip_nulls(jsonb_build_object(
            'id', payload -> 'id', 'type', payload -> 'type', 'created', payload -> 'created',
            'redacted_at', CAST(:now AS text)))
     WHERE provider_event_id IN (
        SELECT provider_event_id FROM billing_events
         WHERE processed_at IS NOT NULL AND received_at < :cutoff AND NOT (payload ? 'redacted_at')
         ORDER BY provider_event_id
         LIMIT :limit
           FOR UPDATE SKIP LOCKED
    )
    """
)
_REDACT_AUDIT_IPS = text("SELECT public.stockwright_redact_audit_ips(:cutoff, :limit)")
_SCRUB_DELETED_ORG_AUDIT = text("SELECT public.stockwright_scrub_deleted_org_audit(:org_id, :limit)")


@dataclass(frozen=True, slots=True)
class _Budget:
    batch: int
    batches: int


def _budget(settings: Settings) -> _Budget:
    return _Budget(settings.retention_batch_size, settings.retention_max_batches)


def _drain(budget: _Budget, step: Callable[[int], int]) -> int:
    """Run ``step(limit)`` until it affects fewer than ``limit`` rows or the batch budget is spent."""
    total = 0
    for _ in range(budget.batches):
        affected = step(budget.batch)
        total += affected
        if affected < budget.batch:
            break
    return total


def _rowcount(result: Any) -> int:
    count = getattr(result, "rowcount", 0)
    return int(count) if count is not None and count > 0 else 0


# --- rules ----------------------------------------------------------------------------------------------


def redact_email_payloads(database: Database, settings: Settings, now: datetime) -> int:
    """Finished ``send_email`` jobs keep only their template name: recipient addresses and ids go."""
    cutoff = now - timedelta(days=settings.retention_email_payload_days)

    def step(limit: int) -> int:
        with database.transaction() as db:
            params = {
                "now": now.isoformat(),
                "pattern": _SQL_ADDRESS_PATTERN,
                "cutoff": cutoff,
                "limit": limit,
            }
            return _rowcount(db.execute(_REDACT_EMAIL_JOBS, params))

    return _drain(_budget(settings), step)


def forget_user_email_jobs(db: Session, *, user_id: uuid.UUID, email: str, now: datetime) -> int:
    """Account deletion: redact every ``send_email`` job addressed to the user and cancel queued ones.

    Runs in the caller's transaction, before the address is scrubbed from the user row. A job already running
    composes against the deleted account and sends nothing.
    """
    params = {
        "now": now.isoformat(),
        "pattern": _SQL_ADDRESS_PATTERN,
        "user_id": str(user_id),
        "email": email,
    }
    return _rowcount(db.execute(_FORGET_USER_EMAIL_JOBS, params))


def _job_references() -> tuple[list[Column[Any]], list[Column[Any]]]:
    """Columns that reference ``jobs.id``, from the ORM metadata: (platform columns, tenant columns)."""
    platform: list[Column[Any]] = []
    tenant: list[Column[Any]] = []
    for table in Base.metadata.sorted_tables:
        for fk in table.foreign_keys:
            if fk.column.table.name == Job.__tablename__ and table.name != Job.__tablename__:
                (tenant if table.name in TENANT_TABLE_NAMES else platform).append(fk.parent)
    return platform, tenant


@contextmanager
def _scope(database: Database, org_id: uuid.UUID | None) -> Iterator[Session]:
    if org_id is None:
        with database.transaction() as db:
            yield db
    else:
        with database.tenant_tx(org_id) as db:
            yield db


def purge_jobs(database: Database, settings: Settings, now: datetime) -> int:
    """Delete jobs finished more than ``RETENTION_JOB_DAYS`` ago, except those still meaningful elsewhere.

    Kept: jobs with an idempotency key (they deduplicate re-submissions and are the ingest/backtest history an
    upload or backtest points to), jobs referenced by a foreign key from any table (backtests, forecast runs;
    discovered from the metadata, checked per tenant under row-level security), and failed ``delete_org``
    jobs, which mark an erasure that still needs an operator. Audit entries carry the job id themselves.
    """
    cutoff = now - timedelta(days=settings.retention_job_days)
    platform_refs, tenant_refs = _job_references()
    finished = func.coalesce(Job.finished_at, Job.updated_at)
    budget = _budget(settings)
    deleted = 0
    cursor: tuple[datetime, uuid.UUID] | None = None
    for _ in range(budget.batches):
        query = (
            select(Job.id, Job.org_id, finished.label("finished"))
            .where(
                Job.status.in_(TERMINAL_JOB_STATUSES),
                finished < cutoff,
                Job.idempotency_key.is_(None),
                ~and_(Job.kind == "delete_org", Job.status == JobStatus.FAILED.value),
                *(~select(column).where(column == Job.id).exists() for column in platform_refs),
            )
            .order_by(finished, Job.id)
            .limit(budget.batch)
        )
        if cursor is not None:
            query = query.where(or_(finished > cursor[0], and_(finished == cursor[0], Job.id > cursor[1])))
        with database.transaction() as db:
            candidates = db.execute(query).all()
        if not candidates:
            break
        cursor = (candidates[-1].finished, candidates[-1].id)
        by_org: dict[uuid.UUID | None, list[uuid.UUID]] = {}
        for row in candidates:
            by_org.setdefault(row.org_id, []).append(row.id)
        for org_id, ids in by_org.items():
            with _scope(database, org_id) as db:
                referenced: set[uuid.UUID] = set()
                if org_id is not None:
                    for column in tenant_refs:
                        referenced.update(db.scalars(select(column).where(column.in_(ids))))
                doomed = [job_id for job_id in ids if job_id not in referenced]
                if doomed:
                    deleted += _rowcount(
                        db.execute(
                            delete(Job).where(
                                Job.id.in_(doomed), Job.status.in_(TERMINAL_JOB_STATUSES), finished < cutoff
                            )
                        )
                    )
        if len(candidates) < budget.batch:
            break
    return deleted


def expire_exports(database: Database, settings: Settings, now: datetime) -> int:
    """Delete export archives ``RETENTION_EXPORT_DAYS`` after their job finished (GET then answers 410).

    Archives whose job row no longer exists, and leftover ``.partial`` files, go once their file is that old.
    """
    orgs = settings.artifact_dir / "orgs"
    if not orgs.is_dir():
        return 0
    cutoff = now - timedelta(days=settings.retention_export_days)
    archives: dict[uuid.UUID, Path] = {}
    removed = 0
    for path in orgs.glob("*/exports/*"):
        if path.suffix == ".zip":
            try:
                archives[uuid.UUID(path.stem)] = path
            except ValueError:
                continue
        elif path.suffix == ".partial" and _older_than(path, cutoff):
            removed += _unlink(path)
    ids = list(archives)
    for start in range(0, len(ids), settings.retention_batch_size):
        chunk = ids[start : start + settings.retention_batch_size]
        with database.transaction() as db:
            jobs = {
                row.id: row
                for row in db.execute(select(Job.id, Job.status, Job.finished_at).where(Job.id.in_(chunk)))
            }
        for job_id in chunk:
            job = jobs.get(job_id)
            if job is None:
                expired = _older_than(archives[job_id], cutoff)
            else:
                expired = job.status in TERMINAL_JOB_STATUSES and (
                    job.finished_at is None or job.finished_at < cutoff
                )
            if expired:
                removed += _unlink(archives[job_id])
    return removed


def purge_one_time_tokens(database: Database, settings: Settings, now: datetime) -> int:
    """Verification, reset and invitation tokens (with invitee addresses) go some days after use or expiry."""
    cutoff = now - timedelta(days=settings.retention_token_days)

    def step(limit: int) -> int:
        batch = (
            select(OneTimeToken.id)
            .where(or_(OneTimeToken.expires_at < cutoff, OneTimeToken.used_at < cutoff))
            .order_by(OneTimeToken.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        with database.transaction() as db:
            return _rowcount(
                db.execute(delete(OneTimeToken).where(OneTimeToken.id.in_(batch.scalar_subquery())))
            )

    return _drain(_budget(settings), step)


def purge_sessions(database: Database, settings: Settings, now: datetime) -> int:
    """Sessions (with their IP and user agent) go ``RETENTION_SESSION_DAYS`` after they ended."""
    cutoff = now - timedelta(days=settings.retention_session_days)

    def step(limit: int) -> int:
        batch = (
            select(UserSession.id)
            .where(
                or_(
                    UserSession.expires_at < cutoff,
                    UserSession.idle_expires_at < cutoff,
                    UserSession.revoked_at < cutoff,
                )
            )
            .order_by(UserSession.id)
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        with database.transaction() as db:
            return _rowcount(
                db.execute(delete(UserSession).where(UserSession.id.in_(batch.scalar_subquery())))
            )

    return _drain(_budget(settings), step)


def prune_rate_limits(database: Database, settings: Settings, now: datetime) -> int:
    """Buckets idle long enough to have refilled completely carry no state worth keeping."""
    cutoff = now - timedelta(hours=settings.retention_rate_limit_hours)

    def step(limit: int) -> int:
        with database.transaction() as db:
            return _rowcount(db.execute(_PRUNE_RATE_LIMITS, {"cutoff": cutoff, "limit": limit}))

    return _drain(_budget(settings), step)


def redact_billing_events(database: Database, settings: Settings, now: datetime) -> int:
    """Processed Stripe events keep id, type and creation time (idempotency); the customer details go."""
    cutoff = now - timedelta(days=settings.retention_billing_event_days)

    def step(limit: int) -> int:
        with database.transaction() as db:
            params = {"now": now.isoformat(), "cutoff": cutoff, "limit": limit}
            return _rowcount(db.execute(_REDACT_BILLING_EVENTS, params))

    return _drain(_budget(settings), step)


def redact_audit_ips(database: Database, settings: Settings, now: datetime) -> int:
    """Audit entries lose their client IP after ``RETENTION_AUDIT_IP_DAYS`` (the entry itself is kept)."""
    cutoff = now - timedelta(days=settings.retention_audit_ip_days)

    def step(limit: int) -> int:
        with database.transaction() as db:
            return int(db.execute(_REDACT_AUDIT_IPS, {"cutoff": cutoff, "limit": limit}).scalar_one())

    return _drain(_budget(settings), step)


def scrub_deleted_org_audit(database: Database, settings: Settings, org_id: uuid.UUID) -> int:
    """Replace the audit details of a deleted organisation (names, product fields) with a marker.

    Unbounded by the batch budget: organisation deletion must finish, so this loops until nothing is left.
    """
    total = 0
    while True:
        with database.transaction() as db:
            changed = int(
                db.execute(
                    _SCRUB_DELETED_ORG_AUDIT, {"org_id": org_id, "limit": settings.retention_batch_size}
                ).scalar_one()
            )
        total += changed
        if changed < settings.retention_batch_size:
            return total


def purge_raw_upload_data(database: Database, settings: Settings, now: datetime) -> dict[str, int]:
    """Raw upload content goes ``RETENTION_RAW_UPLOAD_DAYS`` after the upload was last processed.

    Quarantine rows hold the rejected rows as uploaded (customer ids already replaced by their HMAC), and the
    stored files hold every row exactly as uploaded, raw customer ids included. Accepted rows live on in
    ``order_lines``; the upload's counts and report are kept. Only finished (accepted or rejected) uploads
    lose their data; a re-upload of the same bytes stores the file again.
    """
    cutoff = now - timedelta(days=settings.retention_raw_upload_days)
    budget = _budget(settings)
    rows = files = 0
    last: uuid.UUID | None = None
    while True:
        with database.transaction() as db:
            page = select(Organization.id).order_by(Organization.id).limit(budget.batch)
            org_ids = list(db.scalars(page if last is None else page.where(Organization.id > last)))
        for org_id in org_ids:
            rows += _purge_quarantine_rows(database, budget, org_id, cutoff)
            files += _purge_upload_files(database, settings, org_id, cutoff)
        if len(org_ids) < budget.batch:
            return {"quarantine_rows": rows, "upload_files": files}
        last = org_ids[-1]


def _old_uploads(org_id: uuid.UUID, cutoff: datetime) -> Any:
    return select(Upload.id).where(
        Upload.org_id == org_id, Upload.status.in_(_TERMINAL_UPLOAD_STATUSES), Upload.updated_at < cutoff
    )


def _purge_quarantine_rows(database: Database, budget: _Budget, org_id: uuid.UUID, cutoff: datetime) -> int:
    def step(limit: int) -> int:
        batch = (
            select(QuarantineRow.id)
            .where(QuarantineRow.org_id == org_id, QuarantineRow.upload_id.in_(_old_uploads(org_id, cutoff)))
            .limit(limit)
            .with_for_update(skip_locked=True)
        )
        with database.tenant_tx(org_id) as db:
            return _rowcount(
                db.execute(delete(QuarantineRow).where(QuarantineRow.id.in_(batch.scalar_subquery())))
            )

    return _drain(budget, step)


def _purge_upload_files(database: Database, settings: Settings, org_id: uuid.UUID, cutoff: datetime) -> int:
    directory = org_root(settings, org_id) / "uploads"
    if not directory.is_dir():
        return 0
    with database.tenant_tx(org_id) as db:
        # Files still needed: uploads not yet finished, or finished within the retention window.
        keep = set(
            db.scalars(
                select(Upload.sha256).where(
                    Upload.org_id == org_id,
                    or_(Upload.status.notin_(_TERMINAL_UPLOAD_STATUSES), Upload.updated_at >= cutoff),
                )
            )
        )
    removed = 0
    for path in directory.iterdir():
        stored = _SHA256_NAME.fullmatch(path.name) is not None or path.suffix == ".partial"
        if stored and path.name not in keep and _older_than(path, cutoff):
            removed += _unlink(path)
    return removed


def _older_than(path: Path, cutoff: datetime) -> bool:
    try:
        return path.stat().st_mtime < cutoff.timestamp()
    except FileNotFoundError:
        return False


def _unlink(path: Path) -> int:
    try:
        path.unlink()
    except FileNotFoundError:
        return 0
    return 1


# --- the run ---------------------------------------------------------------------------------------------

_Rule = Callable[[Database, Settings, datetime], int | dict[str, int]]
RULES: dict[str, _Rule] = {
    "email_payloads_redacted": redact_email_payloads,
    "exports_expired": expire_exports,
    "jobs_deleted": purge_jobs,
    "one_time_tokens_deleted": purge_one_time_tokens,
    "sessions_deleted": purge_sessions,
    "rate_limit_buckets_deleted": prune_rate_limits,
    "billing_events_redacted": redact_billing_events,
    "audit_ips_redacted": redact_audit_ips,
    "raw_upload_data_deleted": purge_raw_upload_data,
}


def run_retention(database: Database, settings: Settings, *, now: datetime | None = None) -> dict[str, Any]:
    """Apply every rule once. Returns per-rule counts (and the names of rules that failed).

    Returns ``{"skipped": True}`` when another worker holds the retention lock.
    """
    moment = now or utcnow()
    with database.engine.connect() as connection:
        # Autocommit: the lock connection must not sit idle inside a transaction while the rules run.
        lock_conn = connection.execution_options(isolation_level="AUTOCOMMIT")
        if not lock_conn.execute(
            text("SELECT pg_try_advisory_lock(:id)"), {"id": RETENTION_LOCK_ID}
        ).scalar():
            return {"skipped": True}
        try:
            report: dict[str, Any] = {}
            failed: list[str] = []
            for name, rule in RULES.items():
                try:
                    report[name] = rule(database, settings, moment)
                except (SQLAlchemyError, OSError) as exc:
                    failed.append(name)
                    # Exception text can carry SQL parameters; the class name is enough to find it.
                    logger.warning("retention rule failed", extra={"rule": name, "error": type(exc).__name__})
            if failed:
                report["failed"] = failed
            return report
        finally:
            lock_conn.execute(text("SELECT pg_advisory_unlock(:id)"), {"id": RETENTION_LOCK_ID})
