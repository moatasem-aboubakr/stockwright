"""CSV uploads and API ingest (ARCHITECTURE §5 Data/Ingest, §6 ``ingest_upload`` and ``rebuild_demand``, §7).

Request side (``create_upload``): the per-organisation rate limit, the file-name and size checks, a streamed
gzip decompression with a hard cap on the decompressed size (decompression bombs stop at the cap), strict
UTF-8 validation, and content-addressed storage under ``org_root/uploads/<sha256>`` (user-supplied names are
never used as paths). Re-uploading the same bytes for the same kind returns the existing upload.

Worker side (``ingest_upload``): parsing with pandas, the data contracts of ``ml.data.contracts``, plan
entitlements (SKU limit), then one tenant transaction writing accepted rows, up to 1,000 quarantine rows and
the report. Order uploads enqueue ``rebuild_demand``, which rebuilds ``demand_weekly`` from all order lines.
Customer ids are replaced by a keyed hash before anything is stored.
"""

from __future__ import annotations

import codecs
import gzip
import hashlib
import io
import logging
import os
import re
import tempfile
import uuid
import zlib
from collections.abc import Collection, Iterator, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import Any, Final

import numpy as np
import pandas as pd
from sqlalchemy import ColumnElement, and_, delete, func, insert, or_, select, text
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.orm import Session

from stockwright.app.config import Settings
from stockwright.app.context import Platform
from stockwright.app.db import Database, bind_tenant
from stockwright.app.errors import (
    BadRequestError,
    PlanLimitExceededError,
    ServiceUnavailableError,
    not_found,
)
from stockwright.app.models import (
    DemandWeekly,
    InventorySnapshot,
    Job,
    JobStatus,
    OrderLine,
    Product,
    QuarantineRow,
    Upload,
    UploadKind,
    UploadStatus,
    UsageMetric,
)
from stockwright.app.services import audit
from stockwright.app.services.access import OrgAccess
from stockwright.app.services.audit import Actor
from stockwright.app.services.billing import Entitlement, ensure_within_limit, record_usage
from stockwright.app.services.jobs import enqueue
from stockwright.app.services.panel import customer_ref, json_safe
from stockwright.app.storage import org_root
from stockwright.ml.constants import week_floor
from stockwright.ml.data.contracts import (
    IngestReference,
    Limits,
    ValidationResult,
    validate_inventory,
    validate_order_lines,
    validate_products,
)
from stockwright.ml.data.weekly import to_weekly

logger = logging.getLogger(__name__)

_GZIP_MAGIC: Final[bytes] = b"\x1f\x8b"
_CHUNK: Final[int] = 1 << 20
_BATCH: Final[int] = 5_000
_MAX_FILENAME: Final[int] = 200
_CONTROL = re.compile(r"[\x00-\x1f\x7f]")
UPLOAD_BUCKET: Final[str] = "upload_org"
# Optimistic retries when a concurrent ingest or rebuild of the same organisation changed the order lines
# between this job's read and its write (only possible with more than one worker process).
_CONCURRENT_ATTEMPTS: Final[int] = 5


class ConcurrentChangeError(RuntimeError):
    """The organisation's order lines kept changing under this job; the queue retries it with backoff."""


class UploadAction:
    CREATED = "upload.created"
    REPROCESSED = "upload.reprocessed"


class PayloadError(BadRequestError):
    """The uploaded bytes are not an acceptable CSV (type, encoding, compression or size)."""


@dataclass(frozen=True)
class StoredPayload:
    sha256: str
    gzipped: bool
    size_bytes: int


# --- payload checks -----------------------------------------------------------------------------------


def clean_filename(name: str | None, *, fallback: str = "upload.csv") -> str:
    """A display name only (never a path): the last path segment without control characters."""
    if not name:
        return fallback
    base = PurePosixPath(name.replace("\\", "/")).name
    base = _CONTROL.sub("", base).strip()[:_MAX_FILENAME]
    return base or fallback


def naive_utc(moment: datetime) -> pd.Timestamp:
    """A timezone-naive UTC timestamp (the convention of the ML frames)."""
    stamp = pd.Timestamp(moment)
    return stamp.tz_convert("UTC").tz_localize(None) if stamp.tzinfo is not None else stamp


def _is_gzip(data: bytes) -> bool:
    return data[:2] == _GZIP_MAGIC


def check_filename(filename: str, data: bytes) -> None:
    lowered = filename.lower()
    if not (lowered.endswith(".csv") or lowered.endswith(".csv.gz")):
        raise PayloadError("unsupported_file_type", "Upload a .csv or .csv.gz file.")
    if lowered.endswith(".gz") and not _is_gzip(data):
        raise PayloadError("malformed_gzip", "The file is named .gz but is not gzip-compressed.")


def _decompressed(data: bytes, cap: int) -> Iterator[bytes]:
    """Yield the decompressed content in chunks, refusing anything beyond ``cap`` bytes."""
    if not _is_gzip(data):
        if len(data) > cap:
            raise PayloadError("file_too_large", f"The file exceeds {cap} bytes.")
        yield data
        return
    total = 0
    try:
        with gzip.GzipFile(fileobj=io.BytesIO(data)) as stream:
            while chunk := stream.read(_CHUNK):
                total += len(chunk)
                if total > cap:
                    raise PayloadError(
                        "decompressed_too_large",
                        f"The decompressed file exceeds {cap} bytes.",
                        details={"limit": cap},
                    )
                yield chunk
    except (OSError, EOFError, zlib.error) as exc:
        raise PayloadError("malformed_gzip", "The gzip data is corrupt or truncated.") from exc


def check_payload(data: bytes, cap: int) -> None:
    """Stream the payload once: decompressed-size cap and strict UTF-8 (a leading BOM is allowed)."""
    if not data:
        raise PayloadError("empty_file", "The file is empty.")
    decoder = codecs.getincrementaldecoder("utf-8")(errors="strict")
    seen = 0
    try:
        for chunk in _decompressed(data, cap):
            seen += len(chunk)
            if b"\x00" in chunk:
                raise _nul_bytes()
            decoder.decode(chunk, final=False)
        decoder.decode(b"", final=True)
    except UnicodeDecodeError as exc:
        raise PayloadError("bad_encoding", "The file must be UTF-8 encoded text.") from exc
    if seen == 0:
        raise PayloadError("empty_file", "The file is empty.")


def _nul_bytes() -> PayloadError:
    # PostgreSQL text cannot hold NUL, so such a file could never be stored (docs/security/ISSUES.md SEC-03).
    return PayloadError("bad_encoding", "The file contains NUL bytes; upload a plain-text CSV file.")


def decode_payload(data: bytes, cap: int) -> str:
    raw = b"".join(_decompressed(data, cap))
    try:
        text_data = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise PayloadError("bad_encoding", "The file must be UTF-8 encoded text.") from exc
    if "\x00" in text_data:
        raise _nul_bytes()
    return text_data


_FIELD_END = re.compile(r"[,\r\n]")
_CONTENT = re.compile(r"[^ \t]")


def header_width(text_data: str, limit: int, max_chars: int) -> int | None:
    """An upper bound on the fields of the header record pandas reads, counted up to ``limit + 1`` within the
    first ``max_chars`` characters, in linear time and constant memory. None when that record does not end
    within ``max_chars`` characters.

    pandas skips leading lines that hold only spaces and tabs (and, after a line ended by a lone CR, may
    drop or re-read a delimiter), so its header is the first record with other content. Records before it
    that hold only spaces, tabs and commas add their commas to the count, so no way pandas joins or skips
    them can yield a wider header than the bound. A quote opens a quoted field only at the start of a field
    (``""`` inside it is a literal quote); elsewhere it is an ordinary character, as for pandas.

    pandas de-duplicates repeated column names in time quadratic in their number, so a header of a few
    hundred thousand identical names would occupy a worker for the job's whole time limit before the
    contract's column limit could reject it (docs/security/ISSUES.md SEC-01).
    """
    end = min(len(text_data), max_chars)
    truncated = len(text_data) > max_chars
    count, position = 0, 0
    while True:
        fields, content = 1, False
        while True:
            if position < end and text_data[position] == '"':
                content = True
                position += 1
                while True:
                    closing = text_data.find('"', position, end)
                    if closing < 0:
                        return None if truncated else count + fields
                    if closing + 1 < end and text_data[closing + 1] == '"':
                        position = closing + 2
                        continue
                    position = closing + 1
                    break
            match = _FIELD_END.search(text_data, position, end)
            stop = match.start() if match else end
            content = content or _CONTENT.search(text_data, position, stop) is not None
            if match is None:
                return None if truncated else count + fields
            position = match.end()
            if match.group() != ",":
                break
            fields += 1
            if count + fields > limit:
                return count + fields
        if content:
            return count + fields
        count += fields - 1


def read_table(
    text_data: str, max_rows: int, *, max_columns: int | None = None, max_cell_length: int = 1_000
) -> pd.DataFrame:
    """Parse CSV text as strings only. At most ``max_rows + 1`` rows are read, so an oversized file is
    rejected by the contract's row limit without parsing all of it. With ``max_columns``, the header is
    checked first: wider than ``max_columns``, or longer than ``max_columns`` cells of ``max_cell_length``
    characters could be, and the file is rejected before pandas parses it."""
    if max_columns is not None:
        scan = max_columns * (max_cell_length + 3) + 2
        width = header_width(text_data, max_columns, scan)
        if width is None:
            raise PayloadError(
                "header_too_long",
                f"The header row is longer than {scan} characters.",
                details={"limit": scan},
            )
        if width > max_columns:
            raise PayloadError(
                "too_many_columns",
                f"The file has more than {max_columns} columns.",
                details={"limit": max_columns},
            )
    try:
        return pd.read_csv(
            io.StringIO(text_data),
            dtype=str,
            keep_default_na=False,
            na_filter=False,
            nrows=max_rows + 1,
            on_bad_lines="error",
        )
    except pd.errors.EmptyDataError as exc:
        raise PayloadError("empty_file", "The file has no header row.") from exc
    except (pd.errors.ParserError, ValueError) as exc:
        raise PayloadError("malformed_csv", f"The CSV could not be parsed: {str(exc)[:200]}") from exc


def upload_path(settings: Settings, org_id: uuid.UUID, sha256: str) -> Path:
    return org_root(settings, org_id) / "uploads" / sha256


def store_bytes(settings: Settings, org_id: uuid.UUID, data: bytes) -> StoredPayload:
    """Content-addressed, atomic write; identical bytes are stored once.

    A storage failure (disk full, read-only or missing volume) leaves no partial file behind and raises the
    503 ``storage_unavailable`` error, so the caller's transaction rolls back and no upload row is written.
    """
    digest = hashlib.sha256(data).hexdigest()
    destination = upload_path(settings, org_id, digest)
    if not destination.is_file():
        try:
            destination.parent.mkdir(parents=True, exist_ok=True)
            fd, tmp_name = tempfile.mkstemp(dir=destination.parent, suffix=".partial")
            try:
                with os.fdopen(fd, "wb") as handle:
                    handle.write(data)
                Path(tmp_name).replace(destination)
            finally:
                Path(tmp_name).unlink(missing_ok=True)
        except OSError as exc:
            logger.error("upload storage failed", extra={"error": type(exc).__name__, "errno": exc.errno})
            raise ServiceUnavailableError(
                "storage_unavailable", "The file could not be stored. Try again later."
            ) from exc
    return StoredPayload(sha256=digest, gzipped=_is_gzip(data), size_bytes=len(data))


# --- request side -------------------------------------------------------------------------------------


def create_upload(
    db: Session,
    platform: Platform,
    access: OrgAccess,
    *,
    kind: UploadKind,
    filename: str,
    data: bytes,
    via: str = "upload",
) -> tuple[Upload, bool]:
    """Rate-limit, validate, store and enqueue an upload. Returns ``(upload, created)``; ``created`` is False
    when the same bytes were already uploaded for this kind (idempotent re-upload)."""
    settings = platform.settings
    platform.limiter.enforce(UPLOAD_BUCKET, str(access.org_id), settings.rate_limit_upload_org)
    return register_upload(
        db,
        settings,
        access.org_id,
        kind=kind,
        filename=filename,
        data=data,
        created_by=access.user_id,
        actor=access.actor,
        via=via,
        enqueue_ingest=True,
    )


def register_upload(
    db: Session,
    settings: Settings,
    org_id: uuid.UUID,
    *,
    kind: UploadKind,
    filename: str,
    data: bytes,
    created_by: uuid.UUID | None,
    actor: Actor,
    via: str,
    enqueue_ingest: bool,
) -> tuple[Upload, bool]:
    """Validate and store the bytes and create the upload row (the caller's transaction)."""
    if len(data) > settings.max_upload_bytes:
        raise PayloadError("file_too_large", f"The file exceeds {settings.max_upload_bytes} bytes.")
    check_filename(filename, data)
    check_payload(data, settings.upload_max_decompressed_bytes)
    digest = hashlib.sha256(data).hexdigest()

    bind_tenant(db, org_id)
    existing = db.scalars(
        select(Upload)
        .where(Upload.org_id == org_id, Upload.sha256 == digest, Upload.kind == kind.value)
        .with_for_update()
    ).one_or_none()
    if existing is not None:
        if existing.status == UploadStatus.REJECTED.value or (
            enqueue_ingest and _ingest_abandoned(db, existing)
        ):
            _reprocess(
                db,
                settings,
                existing,
                data,
                created_by=created_by,
                actor=actor,
                via=via,
                enqueue_ingest=enqueue_ingest,
            )
        return existing, False
    stored = store_bytes(settings, org_id, data)
    statement = (
        pg_insert(Upload)
        .values(
            org_id=org_id,
            kind=kind.value,
            filename=filename,
            sha256=stored.sha256,
            size_bytes=stored.size_bytes,
            status=UploadStatus.PENDING.value,
            created_by=created_by,
        )
        .on_conflict_do_nothing(index_elements=["org_id", "sha256", "kind"])
        .returning(Upload.id)
    )
    inserted = db.execute(statement).scalar_one_or_none()
    if inserted is None:  # a concurrent request stored the same file first
        return db.scalars(
            select(Upload).where(Upload.org_id == org_id, Upload.sha256 == digest, Upload.kind == kind.value)
        ).one(), False
    upload = db.get_one(Upload, inserted)
    if enqueue_ingest:
        enqueue(
            db,
            "ingest_upload",
            org_id=org_id,
            payload={"upload_id": str(upload.id)},
            created_by=created_by,
            idempotency_key=f"ingest:{upload.id}",
        )
    audit.record(
        db,
        UploadAction.CREATED,
        actor=actor,
        org_id=org_id,
        target_type="upload",
        target_id=upload.id,
        details={"kind": kind.value, "sha256": digest, "size_bytes": stored.size_bytes, "via": via},
    )
    return upload, True


def ingest_jobs_filter(org_id: uuid.UUID, upload_id: uuid.UUID) -> ColumnElement[bool]:
    """Jobs that ingested (or re-ingested) an upload: key ``ingest:<id>``, then ``ingest:<id>:<n>``."""
    key = f"ingest:{upload_id}"
    return and_(Job.org_id == org_id, or_(Job.idempotency_key == key, Job.idempotency_key.like(f"{key}:%")))


def _ingest_abandoned(db: Session, upload: Upload) -> bool:
    """Whether an unfinished upload has no ingest job left to finish it (its last job failed for good).

    An ingest writes its rows in one transaction, so a failed attempt wrote nothing and the upload can be
    reset and ingested afresh like a rejected one.
    """
    if upload.status not in (UploadStatus.PENDING.value, UploadStatus.PROCESSING.value):
        return False
    active = db.scalar(
        select(func.count())
        .select_from(Job)
        .where(
            ingest_jobs_filter(upload.org_id, upload.id),
            Job.status.in_((JobStatus.QUEUED.value, JobStatus.RUNNING.value)),
        )
    )
    return not active


def _reprocess(
    db: Session,
    settings: Settings,
    upload: Upload,
    data: bytes,
    *,
    created_by: uuid.UUID | None,
    actor: Actor,
    via: str,
    enqueue_ingest: bool,
) -> None:
    """Queue a rejected (or abandoned) upload for another ingest when the same bytes arrive again.

    A rejection can depend on the organisation's state rather than the file (the SKU plan limit, a stored
    file that went missing), so a re-upload after the merchant fixed that must not keep returning the old
    rejection. A rejected upload wrote no rows, so it is reset and ingested afresh.
    """
    store_bytes(settings, upload.org_id, data)
    upload.status = UploadStatus.PENDING.value
    upload.rows_total = None
    upload.rows_accepted = 0
    upload.rows_quarantined = 0
    upload.report = None
    upload.updated_at = func.now()
    if enqueue_ingest:
        attempt = db.scalar(
            select(func.count()).select_from(Job).where(ingest_jobs_filter(upload.org_id, upload.id))
        )
        enqueue(
            db,
            "ingest_upload",
            org_id=upload.org_id,
            payload={"upload_id": str(upload.id)},
            created_by=created_by,
            idempotency_key=f"ingest:{upload.id}:{int(attempt or 0) + 1}",
        )
    audit.record(
        db,
        UploadAction.REPROCESSED,
        actor=actor,
        org_id=upload.org_id,
        target_type="upload",
        target_id=upload.id,
        details={"kind": upload.kind, "sha256": upload.sha256, "via": via},
    )
    db.flush()


def list_uploads(db: Session, org_id: uuid.UUID, *, offset: int, limit: int) -> tuple[list[Upload], int]:
    bind_tenant(db, org_id)
    total = db.scalar(select(func.count()).select_from(Upload).where(Upload.org_id == org_id)) or 0
    rows = db.scalars(
        select(Upload)
        .where(Upload.org_id == org_id)
        .order_by(Upload.created_at.desc(), Upload.id)
        .offset(offset)
        .limit(limit)
    )
    return list(rows), int(total)


def get_upload(db: Session, org_id: uuid.UUID, upload_id: uuid.UUID) -> Upload:
    bind_tenant(db, org_id)
    upload = db.scalars(select(Upload).where(Upload.org_id == org_id, Upload.id == upload_id)).one_or_none()
    if upload is None:
        raise not_found("upload")
    return upload


def quarantine_page(
    db: Session, org_id: uuid.UUID, upload_id: uuid.UUID, *, reason: str | None, offset: int, limit: int
) -> tuple[list[QuarantineRow], int]:
    get_upload(db, org_id, upload_id)
    query = select(QuarantineRow).where(QuarantineRow.org_id == org_id, QuarantineRow.upload_id == upload_id)
    if reason is not None:
        query = query.where(QuarantineRow.reason_code == reason)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.scalars(query.order_by(QuarantineRow.row_number).offset(offset).limit(limit))
    return list(rows), int(total)


# --- worker side --------------------------------------------------------------------------------------


def _limits(settings: Settings) -> Limits:
    return Limits(
        max_rows=settings.upload_max_rows,
        max_columns=settings.upload_max_columns,
        max_cell_length=settings.upload_max_cell_length,
    )


def ingest_reference(
    db: Session,
    org_id: uuid.UUID,
    *,
    order_ids: Collection[str] | None = None,
    skus: Collection[str] | None = None,
) -> IngestReference:
    """Per-SKU line statistics and known order ids of what the tenant already has (computed in SQL).

    Validation only looks up the order ids and SKUs of the file being ingested, so passing them (the
    stripped cells, as the validator compares them) restricts the reference to those: the stored ids are
    matched in the database instead of all of them being loaded, and the medians are computed for the
    file's SKUs only. ``None`` means everything the tenant has.
    """
    bind_tenant(db, org_id)
    sku_filter = "" if skus is None else "AND sku = ANY(CAST(:skus AS text[]))"
    stats = db.execute(
        text(
            f"""
            SELECT sku,
                   percentile_cont(0.5) WITHIN GROUP (ORDER BY quantity) AS median_quantity,
                   percentile_cont(0.5) WITHIN GROUP (ORDER BY unit_price) AS median_price,
                   count(*) AS n_lines
              FROM order_lines
             WHERE org_id = :org AND quantity > 0 {sku_filter}
             GROUP BY sku
            """  # noqa: S608 - the interpolated filter is one of two fixed strings  # nosec B608
        ),
        {"org": org_id} | ({} if skus is None else {"skus": sorted(skus)}),
    ).all()
    frame = pd.DataFrame(stats, columns=["sku", "median_quantity", "median_price", "n_lines"]).set_index(
        "sku"
    )
    frame = frame.astype({"median_quantity": np.float64, "median_price": np.float64, "n_lines": np.int64})
    if order_ids is None:
        known = db.scalars(select(OrderLine.order_id).where(OrderLine.org_id == org_id).distinct())
    else:
        known = db.scalars(
            text(
                "SELECT DISTINCT order_id FROM order_lines "
                "WHERE org_id = :org AND order_id = ANY(CAST(:ids AS text[]))"
            ),
            {"org": org_id, "ids": sorted(order_ids)},
        )
    return IngestReference(sku_stats=frame, known_order_ids=frozenset(known))


def upload_keys(frame: pd.DataFrame, column: str) -> set[str]:
    """The distinct non-blank stripped cells of ``column`` (header matched as the data contracts do:
    stripped, case-insensitive); empty when the file has no such column."""
    values: set[str] = set()
    for name in frame.columns:
        if str(name).strip().lower() == column:
            values.update(frame[name].astype("string").str.strip().dropna())
    values.discard("")
    return values


def _reject(
    database: Database, org_id: uuid.UUID, upload_id: uuid.UUID, report: dict[str, Any]
) -> dict[str, Any]:
    with database.tenant_tx(org_id) as db:
        upload = db.get_one(Upload, upload_id)
        upload.status = UploadStatus.REJECTED.value
        upload.rows_total = report.get("rows_total")
        upload.rows_accepted = 0
        upload.rows_quarantined = 0
        upload.report = json_safe(report)
        upload.updated_at = func.now()
    return {"upload_id": str(upload_id), "status": UploadStatus.REJECTED.value}


def _error_report(code: str, message: str, details: dict[str, Any] | None = None) -> dict[str, Any]:
    return {
        "rejected": True,
        "rows_total": None,
        "rows_accepted": 0,
        "rows_quarantined": 0,
        "errors": [{"code": code, "message": message, "details": details or {}}],
        "warnings": [],
        "quarantine_reasons": {},
        "flagged_reasons": {},
    }


def ingest_upload(
    database: Database, settings: Settings, org_id: uuid.UUID, upload_id: uuid.UUID, *, now: datetime
) -> dict[str, Any]:
    """Validate a stored upload and write its rows (idempotent: a finished upload is left as it is)."""
    with database.tenant_tx(org_id) as db:
        upload = db.scalars(
            select(Upload).where(Upload.org_id == org_id, Upload.id == upload_id).with_for_update()
        ).one_or_none()
        if upload is None:
            raise LookupError(f"upload {upload_id} not found")
        if upload.status in (UploadStatus.ACCEPTED.value, UploadStatus.REJECTED.value):
            return {"upload_id": str(upload_id), "status": upload.status, "already_processed": True}
        upload.status = UploadStatus.PROCESSING.value
        kind = UploadKind(upload.kind)
        sha256 = upload.sha256

    path = upload_path(settings, org_id, sha256)
    if not path.is_file():
        return _reject(
            database,
            org_id,
            upload_id,
            _error_report("file_missing", "The stored file is no longer available."),
        )
    try:
        frame = read_table(
            decode_payload(path.read_bytes(), settings.upload_max_decompressed_bytes),
            settings.upload_max_rows,
            max_columns=settings.upload_max_columns,
            max_cell_length=settings.upload_max_cell_length,
        )
    except PayloadError as exc:
        return _reject(database, org_id, upload_id, _error_report(exc.code, exc.message, exc.details))

    # Order lines are validated against what the tenant already has (duplicate order ids are quarantined).
    # The reference is read without holding a transaction across validation, so the write re-checks it and
    # validation is repeated if another ingest stored any of the same orders in the meantime. Products and
    # inventory uploads are written on the first attempt.
    for _ in range(_CONCURRENT_ATTEMPTS):
        result = _validate(database, settings, org_id, kind, frame, now=now)
        if result.rejected:
            return _reject(database, org_id, upload_id, result.to_report())
        outcome = _write_result(database, settings, org_id, upload_id, kind=kind, result=result, now=now)
        if outcome is not None:
            return outcome
    raise ConcurrentChangeError(f"order lines of organisation {org_id} kept changing during ingest")


def _validate(
    database: Database,
    settings: Settings,
    org_id: uuid.UUID,
    kind: UploadKind,
    frame: pd.DataFrame,
    *,
    now: datetime,
) -> ValidationResult:
    limits = _limits(settings)
    as_of = naive_utc(now)
    if kind is UploadKind.ORDERS:
        order_ids, skus = upload_keys(frame, "order_id"), upload_keys(frame, "sku")
        with database.tenant_tx(org_id) as db:
            reference = ingest_reference(db, org_id, order_ids=order_ids, skus=skus)
        return validate_order_lines(frame, limits=limits, reference=reference, as_of=as_of)
    if kind is UploadKind.PRODUCTS:
        # A blank cost or price cell keeps the stored value, so the price >= cost rule needs the stored pair.
        with database.tenant_tx(org_id) as db:
            stored = _stored_prices(db, org_id, upload_keys(frame, "sku"))
        return validate_products(frame, limits=limits, stored_prices=stored)
    return validate_inventory(frame, limits=limits, as_of=as_of)


def _stored_prices(db: Session, org_id: uuid.UUID, skus: Collection[str]) -> pd.DataFrame:
    """Stored unit cost and price of the given SKUs, indexed by sku (NaN where not set)."""
    bind_tenant(db, org_id)
    rows = db.execute(
        text(
            "SELECT sku, unit_cost, unit_price FROM products"
            " WHERE org_id = :org AND sku = ANY(CAST(:skus AS text[]))"
        ),
        {"org": org_id, "skus": sorted(skus)},
    ).all()
    frame = pd.DataFrame(rows, columns=["sku", "unit_cost", "unit_price"]).set_index("sku")
    return frame.astype(np.float64)


def _write_result(
    database: Database,
    settings: Settings,
    org_id: uuid.UUID,
    upload_id: uuid.UUID,
    *,
    kind: UploadKind,
    result: ValidationResult,
    now: datetime,
) -> dict[str, Any] | None:
    """Write a validated upload in one transaction. Returns None, writing nothing, when an order upload's
    reference went stale (another ingest stored some of the same order ids after it was read)."""
    accepted = result.accepted
    with database.tenant_tx(org_id) as db:
        upload = db.scalars(select(Upload).where(Upload.id == upload_id).with_for_update()).one()
        if upload.status != UploadStatus.PROCESSING.value:
            return {"upload_id": str(upload_id), "status": upload.status, "already_processed": True}
        # Every ingest of one organisation (any kind) is serialised on one advisory lock held until commit,
        # so the order-id check, the SKU count, the plan-limit check and the inserts cannot interleave.
        db.execute(select(func.pg_advisory_xact_lock(func.hashtext(f"ingest:{org_id}"))))
        if kind is UploadKind.ORDERS and _orders_already_stored(db, org_id, accepted):
            return None
        existing = set(db.scalars(select(Product.sku).where(Product.org_id == org_id)))
        new_skus = sorted(set(accepted["sku"].astype(str)) - existing)
        try:
            ensure_within_limit(db, org_id, Entitlement.SKUS, current=len(existing), requested=len(new_skus))
        except PlanLimitExceededError as exc:
            report = result.to_report() | {
                "rejected": True,
                "errors": [{"code": exc.code, "message": exc.message, "details": exc.details or {}}],
            }
            upload.status = UploadStatus.REJECTED.value
            upload.rows_total = result.rows_total
            upload.report = json_safe(report)
            upload.updated_at = func.now()
            return {"upload_id": str(upload_id), "status": UploadStatus.REJECTED.value}

        if kind is UploadKind.PRODUCTS:
            _upsert_products(db, org_id, accepted, existing)
        else:
            _insert_products(db, org_id, new_skus)
            if kind is UploadKind.ORDERS:
                _insert_order_lines(db, settings, org_id, upload_id, accepted)
            else:
                _upsert_inventory(db, org_id, accepted)
        stored = _insert_quarantine(db, settings, org_id, upload_id, result.quarantined)

        report = result.to_report() | {"quarantine_rows_stored": stored, "skus_created": len(new_skus)}
        upload.status = UploadStatus.ACCEPTED.value
        upload.rows_total = result.rows_total
        upload.rows_accepted = len(accepted)
        upload.rows_quarantined = len(result.quarantined)
        upload.report = json_safe(report)
        upload.updated_at = func.now()
        record_usage(db, org_id, UsageMetric.ROWS_INGESTED, now=now, amount=len(accepted))
        if kind is UploadKind.ORDERS and len(accepted):
            enqueue(db, "rebuild_demand", org_id=org_id, payload={}, idempotency_key=f"rebuild:{upload_id}")
    return {
        "upload_id": str(upload_id),
        "status": UploadStatus.ACCEPTED.value,
        "rows_accepted": len(accepted),
        "rows_quarantined": len(result.quarantined),
    }


def _orders_already_stored(db: Session, org_id: uuid.UUID, accepted: pd.DataFrame) -> bool:
    """Whether any accepted order id is already stored. The caller holds the organisation's ingest lock,
    so the check and the insert that follows cannot interleave with another ingest's."""
    order_ids = sorted(set(accepted["order_id"].astype(str)))
    if not order_ids:
        return False
    clash = db.execute(
        text(
            "SELECT 1 FROM order_lines WHERE org_id = :org AND order_id = ANY(CAST(:ids AS text[])) LIMIT 1"
        ),
        {"org": org_id, "ids": order_ids},
    ).first()
    return clash is not None


def _batched(rows: list[dict[str, Any]]) -> Iterator[list[dict[str, Any]]]:
    for start in range(0, len(rows), _BATCH):
        yield rows[start : start + _BATCH]


def _optional(value: Any) -> Any:
    return None if value is None or pd.isna(value) else value


def _insert_products(db: Session, org_id: uuid.UUID, skus: list[str]) -> None:
    rows = [{"org_id": org_id, "sku": sku} for sku in skus]
    for batch in _batched(rows):
        db.execute(pg_insert(Product).values(batch).on_conflict_do_nothing(index_elements=["org_id", "sku"]))


_PRODUCT_UPDATE = text(
    """
    UPDATE products
       SET description = COALESCE(CAST(:description AS text), description),
           unit_cost = COALESCE(CAST(:unit_cost AS double precision), unit_cost),
           unit_price = COALESCE(CAST(:unit_price AS double precision), unit_price),
           moq = COALESCE(CAST(:moq AS integer), moq),
           case_pack = COALESCE(CAST(:case_pack AS integer), case_pack),
           lead_time_mean_weeks = COALESCE(
               CAST(:lead_time_mean_weeks AS double precision), lead_time_mean_weeks
           ),
           lead_time_cv = COALESCE(CAST(:lead_time_cv AS double precision), lead_time_cv),
           updated_at = now()
     WHERE org_id = :org_id AND sku = :sku
    """
)


def _upsert_products(db: Session, org_id: uuid.UUID, accepted: pd.DataFrame, existing: set[str]) -> None:
    """New SKUs are inserted; for known SKUs a blank optional cell keeps the stored value. ``active`` is
    managed through PATCH only."""
    rows = [
        {
            "org_id": org_id,
            "sku": str(record["sku"]),
            "description": _optional(record["description"]),
            "unit_cost": _optional(record["unit_cost"]),
            "unit_price": _optional(record["unit_price"]),
            "moq": None if _optional(record["moq"]) is None else int(record["moq"]),
            "case_pack": None if _optional(record["case_pack"]) is None else int(record["case_pack"]),
            "lead_time_mean_weeks": _optional(record["lead_time_mean_weeks"]),
            "lead_time_cv": _optional(record["lead_time_cv"]),
        }
        for record in accepted.to_dict("records")
    ]
    fresh = [
        {**row, "moq": row["moq"] or 1, "case_pack": row["case_pack"] or 1}
        for row in rows
        if row["sku"] not in existing
    ]
    for batch in _batched(fresh):
        db.execute(pg_insert(Product).values(batch).on_conflict_do_nothing(index_elements=["org_id", "sku"]))
    known = [row for row in rows if row["sku"] in existing]
    for batch in _batched(known):
        db.execute(_PRODUCT_UPDATE, batch)


def _insert_order_lines(
    db: Session, settings: Settings, org_id: uuid.UUID, upload_id: uuid.UUID, accepted: pd.DataFrame
) -> None:
    ordered_at = pd.DatetimeIndex(accepted["ordered_at"]).tz_localize(UTC).to_pydatetime()
    customers = accepted["customer_id"]
    rows = [
        {
            "org_id": org_id,
            "upload_id": upload_id,
            "order_id": str(order_id),
            "sku": str(sku),
            "ordered_at": stamp,
            "quantity": float(quantity),
            "unit_price": float(price),
            "customer_ref": None if pd.isna(customer) else customer_ref(settings, str(customer)),
        }
        for order_id, sku, stamp, quantity, price, customer in zip(
            accepted["order_id"],
            accepted["sku"],
            ordered_at,
            accepted["quantity"],
            accepted["unit_price"],
            customers,
            strict=True,
        )
    ]
    # render_nulls keeps a batch in one multi-row statement: without it the ORM bulk insert starts a new
    # statement whenever customer_ref switches between a value and None (thousands of round trips).
    statement = insert(OrderLine).execution_options(render_nulls=True)
    for batch in _batched(rows):
        db.execute(statement, batch)


def _upsert_inventory(db: Session, org_id: uuid.UUID, accepted: pd.DataFrame) -> None:
    rows = [
        {
            "org_id": org_id,
            "sku": str(record["sku"]),
            "as_of": pd.Timestamp(record["as_of"]).date(),
            "on_hand": float(record["on_hand"]),
            "on_order": float(record["on_order"]),
        }
        for record in accepted.to_dict("records")
    ]
    for batch in _batched(rows):
        statement = pg_insert(InventorySnapshot).values(batch)
        db.execute(
            statement.on_conflict_do_update(
                index_elements=["org_id", "sku", "as_of"],
                set_={"on_hand": statement.excluded.on_hand, "on_order": statement.excluded.on_order},
            )
        )


def _insert_quarantine(
    db: Session, settings: Settings, org_id: uuid.UUID, upload_id: uuid.UUID, quarantined: pd.DataFrame
) -> int:
    kept = quarantined.head(settings.upload_quarantine_rows_stored)
    rows: list[dict[str, Any]] = []
    for record in kept.to_dict("records"):
        raw = {
            str(k): (None if v is None or pd.isna(v) else str(v))
            for k, v in record.items()
            if k not in ("row_number", "reason_code")
        }
        if "customer_id" in raw:
            customer = raw.pop("customer_id")
            raw["customer_ref"] = None if not customer else customer_ref(settings, customer)
        rows.append(
            {
                "org_id": org_id,
                "upload_id": upload_id,
                "row_number": int(record["row_number"]),
                "reason_code": str(record["reason_code"]),
                "raw": raw,
            }
        )
    for batch in _batched(rows):
        db.execute(insert(QuarantineRow), batch)
    return len(rows)


# --- demand rebuild -----------------------------------------------------------------------------------


def rebuild_demand(database: Database, org_id: uuid.UUID, *, now: datetime) -> dict[str, Any]:
    """Rebuild ``demand_weekly`` for the organisation from all order lines (idempotent).

    The panel ends at the last week with a line, but never includes the calendar week in progress (it is
    incomplete). Weeks inside the panel without a single line are treated as known closures.

    The lines are summed per (SKU, UTC Monday week) in the database, so memory grows with the panel
    (SKUs x weeks), not with the number of order lines; ``to_weekly`` then builds the panel from those
    sums exactly as from the lines (one pre-aggregated row per SKU-week has the same sum and mean).
    """
    for _ in range(_CONCURRENT_ATTEMPTS):
        with database.tenant_tx(org_id) as db:
            weekly = db.execute(_WEEKLY_LINES, {"org": org_id}).all()
        lines_read = sum(int(row.lines) for row in weekly)
        written = _write_demand(database, org_id, _weekly_demand(weekly, now), lines_read=lines_read)
        if written is not None:
            return written
    raise ConcurrentChangeError(f"order lines of organisation {org_id} kept changing during the rebuild")


# Order lines per SKU and ISO week (Monday 00:00 UTC, as ``ml.constants.week_floor`` of the UTC timestamp).
_WEEKLY_LINES = text(
    """
    SELECT sku,
           date_trunc('week', ordered_at AT TIME ZONE 'UTC') AS week,
           sum(quantity) AS quantity,
           avg(unit_price) AS unit_price,
           min(quantity) AS min_quantity,
           count(*) AS lines
      FROM order_lines
     WHERE org_id = :org
     GROUP BY sku, week
    """
)
_DEMAND_BATCH: Final[int] = 50_000
_INSERT_DEMAND = text(
    """
    INSERT INTO demand_weekly (org_id, sku, week, quantity, mean_price, closed)
    SELECT CAST(:org AS uuid), sku, week, quantity, mean_price, closed
      FROM unnest(
               CAST(:sku AS text[]),
               CAST(:week AS date[]),
               CAST(:quantity AS double precision[]),
               CAST(:mean_price AS double precision[]),
               CAST(:closed AS boolean[])
           ) AS rows(sku, week, quantity, mean_price, closed)
    """
)


def _weekly_demand(weekly: Sequence[Any], now: datetime) -> pd.DataFrame:
    """The demand panel from per-(SKU, week) sums of the order lines (``_WEEKLY_LINES`` rows)."""
    lines = pd.DataFrame(
        weekly, columns=["sku", "ordered_at", "quantity", "unit_price", "min_quantity", "lines"]
    )
    demand = pd.DataFrame()
    if not lines.empty:
        if (lines["min_quantity"].astype(np.float64) <= 0).any():
            # What ``to_weekly`` says about the raw lines; a weekly sum would hide a non-positive line.
            raise ValueError(
                "order lines must have positive, finite quantities (cancellations are resolved upstream)"
            )
        lines["ordered_at"] = pd.to_datetime(lines["ordered_at"]).astype("datetime64[ns]")
        lines["quantity"] = lines["quantity"].astype(np.float64)
        lines["unit_price"] = lines["unit_price"].astype(np.float64)
        weeks = week_floor(lines["ordered_at"])
        current_week = pd.Timestamp(week_floor(pd.DatetimeIndex([naive_utc(now)]))[0])
        panel_end = min(pd.Timestamp(weeks.max()), current_week - timedelta(weeks=1))
        first = pd.Timestamp(weeks.min())
        if panel_end >= first:
            calendar = pd.date_range(first, panel_end, freq="7D")
            closures = set(calendar.difference(pd.DatetimeIndex(weeks.unique())))
            demand = to_weekly(
                lines[["sku", "ordered_at", "quantity", "unit_price"]], panel_end=panel_end, closures=closures
            )
    return demand


def _write_demand(
    database: Database, org_id: uuid.UUID, demand: pd.DataFrame, *, lines_read: int
) -> dict[str, Any] | None:
    """Replace ``demand_weekly``; None (nothing written) if order lines were added after they were read.

    Order lines are only ever inserted (never updated or deleted, short of deleting the organisation), so an
    unchanged count under the rebuild lock means the panel was computed from the current lines. Without the
    check, a rebuild that read the lines before a concurrent ingest committed could overwrite the newer
    rebuild that included them. Rows are sent as one array per column (``unnest``), a few statements per
    rebuild instead of one parameter set per row.
    """
    columns: dict[str, list[Any]] = {"sku": [], "week": [], "quantity": [], "mean_price": [], "closed": []}
    if not demand.empty:
        columns = {
            "sku": demand["sku"].astype(str).tolist(),
            "week": [stamp.date() for stamp in pd.DatetimeIndex(demand["week"])],
            "quantity": demand["y"].astype(np.float64).tolist(),
            "mean_price": [None if pd.isna(p) else float(p) for p in demand["price"].to_numpy()],
            "closed": demand["closed"].astype(bool).tolist(),
        }
    n_rows = len(columns["sku"])
    with database.tenant_tx(org_id) as db:
        # Serialise concurrent rebuilds of one organisation (the delete + insert must not interleave).
        db.execute(select(func.pg_advisory_xact_lock(func.hashtext(f"rebuild_demand:{org_id}"))))
        current = db.scalar(select(func.count()).select_from(OrderLine).where(OrderLine.org_id == org_id))
        if int(current or 0) != lines_read:
            return None
        db.execute(delete(DemandWeekly).where(DemandWeekly.org_id == org_id))
        for start in range(0, n_rows, _DEMAND_BATCH):
            batch = {key: values[start : start + _DEMAND_BATCH] for key, values in columns.items()}
            db.execute(_INSERT_DEMAND, {"org": org_id} | batch)
    weeks_total = int(demand["week"].nunique()) if not demand.empty else 0
    return {
        "rows": n_rows,
        "skus": int(demand["sku"].nunique()) if not demand.empty else 0,
        "weeks": weeks_total,
    }
