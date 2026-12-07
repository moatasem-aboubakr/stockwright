"""Organisation data export: a zip of CSV (tenant tables) and JSON (organisation metadata)."""

from __future__ import annotations

import csv
import io
import json
import os
import tempfile
import uuid
import zipfile
from datetime import timedelta
from pathlib import Path
from typing import Any

from sqlalchemy import inspect as sa_inspect
from sqlalchemy import select
from sqlalchemy.orm import Session

from stockwright.app.config import Settings
from stockwright.app.db import Database, utcnow
from stockwright.app.errors import AppError, ConflictError, not_found
from stockwright.app.models import (
    TENANT_MODELS,
    ApiKey,
    AuditLog,
    Base,
    Job,
    JobStatus,
    Membership,
    OneTimeToken,
    Organization,
    Subscription,
    TokenPurpose,
    Usage,
    User,
)
from stockwright.app.security.spreadsheet import csv_cell
from stockwright.app.services import audit
from stockwright.app.services.access import OrgAccess
from stockwright.app.services.audit import AuditAction
from stockwright.app.services.jobs import active_job, enqueue, get_org_job
from stockwright.app.storage import export_path

EXPORT_FORMAT_VERSION = 1
_BATCH = 5_000

# Platform tables that hold organisation rows, and the export document carrying them. Secret columns (key and
# token hashes) are never selected; tests/platform/test_exports_deletion.py checks this mapping is complete.
PLATFORM_DOCUMENTS: dict[str, str] = {
    "organizations": "organization.json",
    "memberships": "members.json",
    "subscriptions": "subscription.json",
    "usage": "usage.json",
    "api_keys": "api_keys.json",
    "audit_log": "audit_log.json",
    "jobs": "jobs.json",
    "one_time_tokens": "invitations.json",
}


def request_export(db: Session, access: OrgAccess) -> Job:
    """Enqueue an export, or return the one already queued/running."""
    existing = active_job(db, access.org_id, "export_org")
    if existing is not None:
        return existing
    job = enqueue(db, "export_org", org_id=access.org_id, payload={}, created_by=access.user_id)
    audit.record(
        db,
        AuditAction.EXPORT_REQUESTED,
        actor=access.actor,
        org_id=access.org_id,
        target_type="job",
        target_id=job.id,
    )
    return job


def export_file(db: Session, settings: Settings, access: OrgAccess, job_id: uuid.UUID) -> Path:
    job = get_org_job(db, access.org_id, job_id)
    if job.kind != "export_org":
        raise not_found("export")
    if job.status != JobStatus.SUCCEEDED.value:
        raise ConflictError(
            "export_not_ready", "The export is not ready yet.", details={"status": job.status}
        )
    path = export_path(settings, access.org_id, job.id)
    if not path.is_file():
        raise AppError(
            "export_expired", "This export is no longer available; request a new one.", status_code=410
        )
    audit.record(
        db,
        AuditAction.EXPORT_DOWNLOADED,
        actor=access.actor,
        org_id=access.org_id,
        target_type="job",
        target_id=job.id,
    )
    return path


def _row_dict(obj: Base, columns: list[str]) -> dict[str, Any]:
    return {name: getattr(obj, name) for name in columns}


def _columns(model: type[Base]) -> list[str]:
    return [attr.key for attr in sa_inspect(model).column_attrs]


def _json_bytes(value: Any) -> bytes:
    return json.dumps(value, default=str, indent=2, ensure_ascii=False).encode()


def _metadata_documents(db: Session, org_id: uuid.UUID) -> dict[str, Any]:
    org = db.get_one(Organization, org_id)
    members = db.execute(
        select(Membership.role, Membership.created_at, User.id, User.email, User.display_name)
        .join(User, User.id == Membership.user_id)
        .where(Membership.org_id == org_id)
    ).all()
    return {
        "organization.json": _row_dict(org, ["id", "name", "slug", "plan", "created_at"]),
        "members.json": [
            {
                "user_id": m.id,
                "email": m.email,
                "display_name": m.display_name,
                "role": m.role,
                "joined_at": m.created_at,
            }
            for m in members
        ],
        "subscription.json": _row_dict(
            db.get_one(Subscription, org_id), ["plan", "status", "current_period_end", "cancel_at_period_end"]
        ),
        "usage.json": [
            _row_dict(u, ["period", "metric", "value"])
            for u in db.scalars(select(Usage).where(Usage.org_id == org_id).order_by(Usage.period))
        ],
        "api_keys.json": [
            _row_dict(k, ["id", "name", "prefix", "scopes", "created_at", "last_used_at", "revoked_at"])
            for k in db.scalars(select(ApiKey).where(ApiKey.org_id == org_id))
        ],
        "audit_log.json": [
            _row_dict(
                a,
                [
                    "id",
                    "actor_user_id",
                    "actor_api_key_id",
                    "action",
                    "target_type",
                    "target_id",
                    "details",
                    "created_at",
                ],
            )
            for a in db.scalars(select(AuditLog).where(AuditLog.org_id == org_id).order_by(AuditLog.id))
        ],
        # Job history without payloads (they hold internal ids, and e-mail jobs may name a recipient).
        "jobs.json": [
            _row_dict(
                j, ["id", "kind", "status", "attempts", "error", "created_by", "created_at", "finished_at"]
            )
            for j in db.scalars(select(Job).where(Job.org_id == org_id).order_by(Job.created_at, Job.id))
        ],
        "invitations.json": [
            _row_dict(t, ["id", "email", "role", "created_by", "created_at", "expires_at", "used_at"])
            for t in db.scalars(
                select(OneTimeToken)
                .where(OneTimeToken.org_id == org_id, OneTimeToken.purpose == TokenPurpose.INVITE.value)
                .order_by(OneTimeToken.created_at, OneTimeToken.id)
            )
        ],
    }


def build_export(
    database: Database, settings: Settings, org_id: uuid.UUID, job_id: uuid.UUID
) -> dict[str, Any]:
    """Write the export zip atomically and return its manifest. Re-running overwrites the same file."""
    destination = export_path(settings, org_id, job_id)
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(dir=destination.parent, suffix=".partial")
    os.close(fd)
    tmp = Path(tmp_name)
    counts: dict[str, int] = {}
    try:
        with zipfile.ZipFile(tmp, "w", compression=zipfile.ZIP_DEFLATED) as archive:
            with database.transaction() as db:
                for name, document in _metadata_documents(db, org_id).items():
                    archive.writestr(name, _json_bytes(document))
            # One tenant transaction gives a consistent snapshot across tables under RLS.
            with database.tenant_tx(org_id) as db:
                for model in TENANT_MODELS:
                    counts[model.__tablename__] = _write_table(archive, db, model, org_id)
            generated_at = utcnow()
            manifest = {
                "format_version": EXPORT_FORMAT_VERSION,
                "org_id": str(org_id),
                "generated_at": generated_at.isoformat(),
                "tables": counts,
            }
            archive.writestr("manifest.json", _json_bytes(manifest))
        tmp.replace(destination)
    finally:
        tmp.unlink(missing_ok=True)
    # Worker maintenance deletes the archive after this (services/retention.py); downloads then answer 410.
    expires_at = generated_at + timedelta(days=settings.retention_export_days)
    return {"rows": counts, "bytes": destination.stat().st_size, "expires_at": expires_at.isoformat()}


def _write_table(archive: zipfile.ZipFile, db: Session, model: type[Base], org_id: uuid.UUID) -> int:
    columns = _columns(model)
    rows = 0
    with (
        archive.open(f"tables/{model.__tablename__}.csv", "w", force_zip64=True) as raw,
        io.TextIOWrapper(raw, encoding="utf-8", newline="") as text,
    ):
        writer = csv.writer(text)
        writer.writerow(columns)
        # RLS already restricts rows to the tenant; the explicit predicate documents intent and uses indexes.
        query = select(*(getattr(model, c) for c in columns)).where(model.__table__.c.org_id == org_id)
        result = db.execute(query.execution_options(yield_per=_BATCH))
        for record in result:
            writer.writerow([csv_cell(value) for value in record])
            rows += 1
    return rows
