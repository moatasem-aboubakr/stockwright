"""Retention policy (services/retention.py) rule by rule, with boundary dates, and log privacy.

Every rule is run with an explicit ``now``; rows are placed one minute either side of the rule's cutoff.
"""

from __future__ import annotations

import io
import json
import logging
import os
import smtplib
import traceback
import uuid
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta
from pathlib import Path
from typing import TYPE_CHECKING, Any

import psycopg
import pyotp
import pytest
from platform_support import (
    CLIENT_IP,
    PASSWORD,
    Account,
    Browser,
    error_code,
    outbox_messages,
    run_jobs,
    token_from,
    unique_email,
)
from psycopg.types.json import Jsonb
from pydantic import ValidationError
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from stockwright.app.config import Settings
from stockwright.app.context import Platform
from stockwright.app.db import utcnow
from stockwright.app.email import EmailMessage
from stockwright.app.logging import JsonFormatter
from stockwright.app.models import Backtest, ForecastRun, ModelVersion, QuarantineRow, Upload
from stockwright.app.services import retention
from stockwright.app.services.notifications import security_notice
from stockwright.app.storage import export_path, org_root
from stockwright.app.worker import handlers
from stockwright.app.worker.executors import InlineExecutor
from stockwright.app.worker.runner import Worker

if TYPE_CHECKING:
    from db_support import TestDatabase

MINUTE = timedelta(minutes=1)


@pytest.fixture
def now() -> datetime:
    return utcnow()


def _insert_job(
    conn: psycopg.Connection,
    *,
    kind: str,
    status: str,
    finished_at: datetime | None,
    updated_at: datetime | None = None,
    payload: dict[str, Any] | None = None,
    org_id: uuid.UUID | None = None,
    error: str | None = None,
    idempotency_key: str | None = None,
) -> uuid.UUID:
    job_id = uuid.uuid4()
    conn.execute(
        "INSERT INTO jobs (id, org_id, kind, status, payload, error, finished_at, updated_at, "
        "idempotency_key) VALUES (%s, %s, %s, %s, %s, %s, %s, coalesce(%s, now()), %s)",
        (
            job_id,
            org_id,
            kind,
            status,
            Jsonb(payload or {}),
            error,
            finished_at,
            updated_at or finished_at,
            idempotency_key,
        ),
    )
    return job_id


def _job(conn: psycopg.Connection, job_id: uuid.UUID) -> tuple[Any, ...] | None:
    return conn.execute("SELECT status, payload, error FROM jobs WHERE id = %s", (job_id,)).fetchone()


# --- send_email payloads ----------------------------------------------------------------------------------


def test_send_email_payloads_are_redacted_after_the_window(
    platform: Platform, settings: Settings, owner_conn: psycopg.Connection, now: datetime
) -> None:
    cutoff = now - timedelta(days=settings.retention_email_payload_days)
    address = unique_email("recipient")
    payload = {"template": "password_reset", "email": address}
    old = _insert_job(
        owner_conn,
        kind="send_email",
        status="failed",
        finished_at=cutoff - MINUTE,
        payload=payload,
        error=f"SMTPRecipientsRefused: {{'{address}': (550, b'<{address}> unknown')}}",
    )
    recent = _insert_job(
        owner_conn, kind="send_email", status="succeeded", finished_at=cutoff + MINUTE, payload=payload
    )
    # Queued (never finished) jobs are left alone however old they are.
    waiting = _insert_job(
        owner_conn,
        kind="send_email",
        status="queued",
        finished_at=None,
        updated_at=cutoff - MINUTE,
        payload=payload,
    )

    assert retention.redact_email_payloads(platform.database, settings, now) == 1
    status, redacted, error = _job(owner_conn, old) or ()
    assert status == "failed"
    assert set(redacted) == {"template", "redacted_at"}
    assert redacted["template"] == "password_reset"
    assert address not in error
    assert "[address]" in error
    assert (_job(owner_conn, recent) or ())[1] == payload
    assert (_job(owner_conn, waiting) or ())[1] == payload
    assert retention.redact_email_payloads(platform.database, settings, now) == 0  # idempotent


# --- finished jobs ----------------------------------------------------------------------------------------


def test_job_references_are_discovered_from_the_metadata() -> None:
    platform_refs, tenant_refs = retention._job_references()
    assert platform_refs == []
    assert {(c.table.name, c.name) for c in tenant_refs} == {
        ("backtests", "job_id"),
        ("forecast_runs", "job_id"),
    }


def test_finished_jobs_are_deleted_except_those_still_referenced(
    *,
    platform: Platform,
    settings: Settings,
    owner_conn: psycopg.Connection,
    make_account: Callable[..., Account],
    make_org: Callable[..., uuid.UUID],
    now: datetime,
) -> None:
    org_id = make_org(make_account("owner"))
    cutoff = now - timedelta(days=settings.retention_job_days)
    old = cutoff - MINUTE

    def job(**kwargs: Any) -> uuid.UUID:
        return _insert_job(
            owner_conn, **{"kind": "export_org", "status": "succeeded", "org_id": org_id, **kwargs}
        )

    expired = job(finished_at=old)
    cancelled = job(status="cancelled", finished_at=None, updated_at=old)
    platform_expired = _insert_job(owner_conn, kind="send_email", status="succeeded", finished_at=old)
    young = job(finished_at=cutoff + MINUTE)
    queued = job(status="queued", finished_at=None, updated_at=old)
    keyed = job(kind="ingest_upload", finished_at=old, idempotency_key=f"ingest:{uuid.uuid4()}")
    failed_deletion = _insert_job(
        owner_conn, kind="delete_org", status="failed", finished_at=old, payload={"org_id": str(uuid.uuid4())}
    )
    backtest_job = job(kind="backtest", finished_at=old)
    forecast_job = job(kind="forecast", finished_at=old)
    with platform.database.tenant_tx(org_id) as db:
        db.add(Backtest(org_id=org_id, config={}, job_id=backtest_job))
        version = ModelVersion(org_id=org_id, family="naive", data_hash="d", code_version="c")
        db.add(version)
        db.flush()
        db.add(
            ForecastRun(org_id=org_id, model_version_id=version.id, origin=now.date(), job_id=forecast_job)
        )

    # Batches of two make the keyset cursor step over the kept rows.
    small = settings.model_copy(update={"retention_batch_size": 2, "retention_max_batches": 100})
    assert retention.purge_jobs(platform.database, small, now) == 3
    for gone in (expired, cancelled, platform_expired):
        assert _job(owner_conn, gone) is None
    for kept in (young, queued, keyed, failed_deletion, backtest_job, forecast_job):
        assert _job(owner_conn, kept) is not None
    assert retention.purge_jobs(platform.database, small, now) == 0


# --- exports ----------------------------------------------------------------------------------------------


def _age(path: Path, moment: datetime) -> None:
    os.utime(path, (moment.timestamp(), moment.timestamp()))


def test_export_archives_expire_and_downloads_then_answer_410(
    *,
    platform: Platform,
    settings: Settings,
    owner_conn: psycopg.Connection,
    make_account: Callable[..., Account],
    make_org: Callable[..., uuid.UUID],
    now: datetime,
) -> None:
    owner = make_account("owner")
    org_id = make_org(owner)
    job_id = owner.browser.post(f"/api/v1/orgs/{org_id}/export").json()["id"]
    run_jobs(platform)
    url = f"/api/v1/orgs/{org_id}/exports/{job_id}"
    assert owner.browser.get(url).status_code == 200
    cutoff = now - timedelta(days=settings.retention_export_days)
    exports_dir = export_path(settings, org_id, uuid.UUID(job_id)).parent
    orphan_old, orphan_new = exports_dir / f"{uuid.uuid4()}.zip", exports_dir / f"{uuid.uuid4()}.zip"
    partial_old = exports_dir / "tmpabc.partial"
    for path in (orphan_old, orphan_new, partial_old):
        path.write_bytes(b"zip")
    _age(orphan_old, cutoff - MINUTE)
    _age(partial_old, cutoff - MINUTE)

    owner_conn.execute("UPDATE jobs SET finished_at = %s WHERE id = %s", (cutoff + MINUTE, job_id))
    assert retention.expire_exports(platform.database, settings, now) == 2
    assert owner.browser.get(url).status_code == 200
    assert orphan_new.exists()
    assert not orphan_old.exists()
    assert not partial_old.exists()

    owner_conn.execute("UPDATE jobs SET finished_at = %s WHERE id = %s", (cutoff - MINUTE, job_id))
    assert retention.expire_exports(platform.database, settings, now) == 1
    expired = owner.browser.get(url)
    assert expired.status_code == 410
    assert error_code(expired) == "export_expired"
    assert retention.expire_exports(platform.database, settings, now) == 0


# --- tokens, sessions, rate-limit buckets -----------------------------------------------------------------


def test_one_time_tokens_are_deleted_after_use_or_expiry_plus_grace(
    platform: Platform,
    settings: Settings,
    owner_conn: psycopg.Connection,
    make_account: Callable[..., Account],
    now: datetime,
) -> None:
    user = make_account("tokens")
    cutoff = now - timedelta(days=settings.retention_token_days)
    rows = {
        "expired_long_ago": (cutoff - MINUTE, None),
        "expired_recently": (cutoff + MINUTE, None),
        "used_long_ago": (now + timedelta(days=1), cutoff - MINUTE),
        "used_recently": (now + timedelta(days=1), cutoff + MINUTE),
        "live": (now + timedelta(days=1), None),
    }
    ids = {}
    for name, (expires_at, used_at) in rows.items():
        ids[name] = owner_conn.execute(
            "INSERT INTO one_time_tokens (user_id, purpose, token_hash, expires_at, used_at) "
            "VALUES (%s, 'reset_password', %s, %s, %s) RETURNING id",
            (user.user_id, os.urandom(32), expires_at, used_at),
        ).fetchone()[0]  # type: ignore[index]
    assert retention.purge_one_time_tokens(platform.database, settings, now) == 2
    remaining = {
        row[0]
        for row in owner_conn.execute("SELECT id FROM one_time_tokens WHERE user_id = %s", (user.user_id,))
    }
    assert remaining == {ids["expired_recently"], ids["used_recently"], ids["live"]}


def test_sessions_are_deleted_a_window_after_they_ended(
    platform: Platform,
    settings: Settings,
    owner_conn: psycopg.Connection,
    make_account: Callable[..., Account],
    now: datetime,
) -> None:
    user = make_account("sessions")
    cutoff = now - timedelta(days=settings.retention_session_days)
    future = now + timedelta(hours=1)
    rows = {
        "absolute_long_ago": (cutoff - MINUTE, cutoff - MINUTE, None),
        "idle_long_ago": (now + timedelta(days=1), cutoff - MINUTE, None),
        "revoked_long_ago": (future, future, cutoff - MINUTE),
        "ended_recently": (cutoff + MINUTE, cutoff + MINUTE, None),
        "revoked_recently": (future, future, cutoff + MINUTE),
    }
    ids = {}
    for name, (expires_at, idle_expires_at, revoked_at) in rows.items():
        ids[name] = owner_conn.execute(
            "INSERT INTO sessions (user_id, token_hash, csrf_hash, last_seen_at, expires_at, "
            "idle_expires_at, revoked_at, ip) "
            "VALUES (%s, %s, %s, %s, %s, %s, %s, '198.51.100.7') RETURNING id",
            (user.user_id, os.urandom(32), os.urandom(32), now, expires_at, idle_expires_at, revoked_at),
        ).fetchone()[0]  # type: ignore[index]
    assert retention.purge_sessions(platform.database, settings, now) == 3
    remaining = {
        row[0]
        for row in owner_conn.execute("SELECT id FROM sessions WHERE id = ANY(%s)", (list(ids.values()),))
    }
    assert remaining == {ids["ended_recently"], ids["revoked_recently"]}
    # The signed-in session made by make_account is untouched.
    assert user.browser.get("/api/v1/auth/me").status_code == 200


def test_idle_rate_limit_buckets_are_pruned(
    platform: Platform, settings: Settings, owner_conn: psycopg.Connection, now: datetime
) -> None:
    cutoff = now - timedelta(hours=settings.retention_rate_limit_hours)
    owner_conn.execute(
        "INSERT INTO rate_limits (key, tokens, updated_at) VALUES ('t:old', 1, %s), ('t:new', 1, %s)",
        (cutoff - MINUTE, cutoff + MINUTE),
    )
    small = settings.model_copy(update={"retention_batch_size": 1})
    assert retention.prune_rate_limits(platform.database, small, now) == 1
    assert [r[0] for r in owner_conn.execute("SELECT key FROM rate_limits WHERE key LIKE 't:%'")] == ["t:new"]


def test_rate_limit_retention_must_cover_the_slowest_refill() -> None:
    # The e-mail bucket refills 3 tokens at 3 per hour: one hour to refill completely.
    with pytest.raises(ValidationError, match="RETENTION_RATE_LIMIT_HOURS"):
        Settings(retention_rate_limit_hours=0.5)
    assert Settings(retention_rate_limit_hours=1.0).retention_rate_limit_hours == 1.0


# --- raw upload data --------------------------------------------------------------------------------------


def _upload(platform: Platform, org_id: uuid.UUID, status: str, rows: int) -> str:
    sha = uuid.uuid4().hex * 2
    with platform.database.tenant_tx(org_id) as db:
        upload = Upload(
            org_id=org_id, kind="orders", filename="o.csv", sha256=sha, size_bytes=3, status=status
        )
        db.add(upload)
        db.flush()
        for number in range(1, rows + 1):
            db.add(
                QuarantineRow(
                    org_id=org_id,
                    upload_id=upload.id,
                    row_number=number,
                    reason_code="bad_date",
                    raw={"n": number},
                )
            )
    return sha


@pytest.fixture
def admin(database: TestDatabase) -> Iterator[psycopg.Connection]:
    """Superuser connection: tenant tables force row security even for their owner."""
    with psycopg.connect(database.admin_url, autocommit=True) as conn:
        yield conn


def test_raw_upload_data_of_finished_uploads_expires(
    *,
    platform: Platform,
    settings: Settings,
    admin: psycopg.Connection,
    make_account: Callable[..., Account],
    make_org: Callable[..., uuid.UUID],
    now: datetime,
) -> None:
    org_id = make_org(make_account("owner"))
    cutoff = now - timedelta(days=settings.retention_raw_upload_days)
    old_accepted = _upload(platform, org_id, "accepted", 3)
    old_rejected = _upload(platform, org_id, "rejected", 1)
    young_accepted = _upload(platform, org_id, "accepted", 2)
    old_pending = _upload(platform, org_id, "pending", 0)
    for sha, moment in (
        (old_accepted, cutoff - MINUTE),
        (old_rejected, cutoff - MINUTE),
        (young_accepted, cutoff + MINUTE),
        (old_pending, cutoff - MINUTE),
    ):
        admin.execute("UPDATE uploads SET updated_at = %s WHERE sha256 = %s", (moment, sha))
    directory = org_root(settings, org_id) / "uploads"
    directory.mkdir(parents=True)
    unknown_old = "f" * 64
    for name in (old_accepted, old_rejected, young_accepted, old_pending, unknown_old, "x.partial", "README"):
        (directory / name).write_bytes(b"raw,customer_id")
        _age(directory / name, cutoff - timedelta(days=1))

    small = settings.model_copy(update={"retention_batch_size": 2})
    result = retention.purge_raw_upload_data(platform.database, small, now)
    assert result == {"quarantine_rows": 4, "upload_files": 4}
    assert sorted(p.name for p in directory.iterdir()) == sorted([young_accepted, old_pending, "README"])
    remaining = admin.execute(
        "SELECT u.sha256, count(q.id) FROM uploads u LEFT JOIN quarantine_rows q ON q.upload_id = u.id "
        "WHERE u.org_id = %s GROUP BY u.sha256",
        (org_id,),
    ).fetchall()
    assert dict(remaining) == {old_accepted: 0, old_rejected: 0, young_accepted: 2, old_pending: 0}
    # Counts and status stay; only the raw content went.
    assert admin.execute(
        "SELECT rows_quarantined, status FROM uploads WHERE sha256 = %s", (old_accepted,)
    ).fetchone() == (0, "accepted")
    assert retention.purge_raw_upload_data(platform.database, small, now) == {
        "quarantine_rows": 0,
        "upload_files": 0,
    }


# --- billing events and audit IPs -------------------------------------------------------------------------


def test_processed_billing_event_payloads_are_redacted(
    platform: Platform, settings: Settings, owner_conn: psycopg.Connection, now: datetime
) -> None:
    cutoff = now - timedelta(days=settings.retention_billing_event_days)
    address = unique_email("payer")

    def event(processed: bool, received_at: datetime) -> str:
        event_id = f"evt_{uuid.uuid4().hex}"
        payload = {
            "id": event_id,
            "type": "checkout.session.completed",
            "created": 1_700_000_000,
            "data": {"object": {"customer_details": {"email": address, "name": "Pat Example"}}},
        }
        owner_conn.execute(
            "INSERT INTO billing_events (provider_event_id, type, payload, received_at, processed_at) "
            "VALUES (%s, %s, %s, %s, %s)",
            (event_id, payload["type"], Jsonb(payload), received_at, received_at if processed else None),
        )
        return event_id

    old, young, unprocessed = (
        event(True, cutoff - MINUTE),
        event(True, cutoff + MINUTE),
        event(False, cutoff - MINUTE),
    )
    assert retention.redact_billing_events(platform.database, settings, now) == 1
    payloads = dict(
        owner_conn.execute(
            "SELECT provider_event_id, payload FROM billing_events WHERE provider_event_id = ANY(%s)",
            ([old, young, unprocessed],),
        ).fetchall()
    )
    assert set(payloads[old]) == {"id", "type", "created", "redacted_at"}
    assert payloads[old]["id"] == old
    assert address not in json.dumps(payloads[old])
    assert address in json.dumps(payloads[young])
    assert address in json.dumps(payloads[unprocessed])
    assert retention.redact_billing_events(platform.database, settings, now) == 0


def test_audit_ips_are_cleared_after_the_window_and_never_earlier(
    platform: Platform,
    settings: Settings,
    owner_conn: psycopg.Connection,
    database: TestDatabase,
    now: datetime,
) -> None:
    cutoff = now - timedelta(days=settings.retention_audit_ip_days)
    action = f"test.retention.{uuid.uuid4().hex[:8]}"
    for created_at in (cutoff - MINUTE, cutoff + MINUTE):
        owner_conn.execute(
            "INSERT INTO audit_log (action, ip, created_at) VALUES (%s, '198.51.100.9', %s)",
            (action, created_at),
        )
    assert retention.redact_audit_ips(platform.database, settings, now) == 1
    rows = owner_conn.execute(
        "SELECT created_at < %s, host(ip) FROM audit_log WHERE action = %s ORDER BY id", (cutoff, action)
    ).fetchall()
    assert rows == [(True, None), (False, "198.51.100.9")]

    with psycopg.connect(database.app_url) as conn:
        # The application cannot use the function to erase recent evidence, nor update the log directly.
        with pytest.raises(psycopg.errors.InvalidParameterValue):
            conn.execute("SELECT stockwright_redact_audit_ips(now() - interval '29 days', 10)")
        conn.rollback()
        with pytest.raises(psycopg.errors.InvalidParameterValue):
            conn.execute("SELECT stockwright_redact_audit_ips(now() - interval '400 days', 0)")
        conn.rollback()
        acl = conn.execute(
            "SELECT proname, proacl::text[] FROM pg_proc WHERE proname IN "
            "('stockwright_redact_audit_ips', 'stockwright_scrub_deleted_org_audit') ORDER BY proname"
        ).fetchall()
    assert [name for name, _ in acl] == [
        "stockwright_redact_audit_ips",
        "stockwright_scrub_deleted_org_audit",
    ]
    for _, entries in acl:
        assert not any(entry.startswith("=") for entry in entries)  # no EXECUTE for PUBLIC
        assert any(entry.startswith("stockwright_app=X/") for entry in entries)


# --- the whole run and the worker hook --------------------------------------------------------------------


def test_run_applies_every_rule_and_is_idempotent(
    platform: Platform, settings: Settings, owner_conn: psycopg.Connection, now: datetime
) -> None:
    stale = _insert_job(
        owner_conn,
        kind="send_email",
        status="succeeded",
        finished_at=now - timedelta(days=settings.retention_job_days + 1),
        payload={"template": "verify_email", "user_id": str(uuid.uuid4())},
    )
    first = retention.run_retention(platform.database, settings, now=now)
    assert set(first) == set(retention.RULES)
    assert first["email_payloads_redacted"] >= 1
    assert first["jobs_deleted"] >= 1
    assert _job(owner_conn, stale) is None
    second = retention.run_retention(platform.database, settings, now=now)
    assert second == {
        name: ({"quarantine_rows": 0, "upload_files": 0} if name == "raw_upload_data_deleted" else 0)
        for name in retention.RULES
    }


def test_only_one_worker_runs_retention_at_a_time(platform: Platform, database: TestDatabase) -> None:
    with psycopg.connect(database.app_url, autocommit=True) as other:
        other.execute("SELECT pg_advisory_lock(%s)", (retention.RETENTION_LOCK_ID,))
        try:
            assert retention.run_retention(platform.database, platform.settings) == {"skipped": True}
        finally:
            other.execute("SELECT pg_advisory_unlock(%s)", (retention.RETENTION_LOCK_ID,))


def test_a_failing_rule_is_reported_and_the_others_still_run(
    platform: Platform, settings: Settings, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    def broken(*_: object) -> int:
        raise OSError("disk unavailable")

    monkeypatch.setitem(retention.RULES, "exports_expired", broken)
    with caplog.at_level(logging.WARNING, logger="stockwright.app.services.retention"):
        report = retention.run_retention(platform.database, settings)
    assert report["failed"] == ["exports_expired"]
    assert "sessions_deleted" in report
    assert any(getattr(r, "rule", None) == "exports_expired" for r in caplog.records)


def test_worker_maintenance_runs_retention_once_per_interval(
    platform: Platform, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls: list[datetime | None] = []

    def fake(database: object, settings: object, *, now: datetime | None = None) -> dict[str, int]:
        calls.append(now)
        return {}

    monkeypatch.setattr("stockwright.app.worker.runner.run_retention", fake)
    worker = Worker(
        platform.settings, platform.database, InlineExecutor(platform.settings, platform.database)
    )
    worker.maintenance()
    worker.maintenance()
    assert len(calls) == 1
    worker.retention(force=True)
    assert len(calls) == 2

    def failing(*_: object, **__: object) -> dict[str, int]:
        raise RuntimeError("boom")

    monkeypatch.setattr("stockwright.app.worker.runner.run_retention", failing)
    worker.retention(force=True)  # logged, never raised: the worker keeps processing jobs


# --- logs carry no secrets --------------------------------------------------------------------------------


@pytest.fixture
def captured_logs() -> Iterator[io.StringIO]:
    """Everything logged at DEBUG and above, rendered exactly as production renders it (JSON lines)."""
    stream = io.StringIO()
    handler = logging.StreamHandler(stream)
    handler.setFormatter(JsonFormatter())
    handler.setLevel(logging.DEBUG)
    root = logging.getLogger()
    previous = root.level
    root.addHandler(handler)
    root.setLevel(logging.DEBUG)
    try:
        yield stream
    finally:
        root.removeHandler(handler)
        root.setLevel(previous)


def test_database_errors_never_echo_statement_parameters(platform: Platform) -> None:
    """A failing statement (timeout, constraint, bad input) is logged with its traceback by the HTTP
    middleware and stored as a job's error; SQLAlchemy would append every bound parameter (addresses, IPs,
    token hashes) to the message unless the engine hides them."""
    address = unique_email("sqlerror")
    with pytest.raises(DBAPIError) as caught, platform.database.transaction() as db:
        db.execute(
            text("SELECT CAST(:number AS integer) WHERE CAST(:email AS text) IS NOT NULL"),
            {"number": "not a number", "email": address},
        )
    rendered = "".join(traceback.format_exception(caught.value))
    assert "invalid input syntax" in rendered  # the server's own message is kept
    assert address not in rendered


def test_auth_flows_never_log_secrets_addresses_or_ips(
    browser: Browser,
    platform: Platform,
    settings: Settings,
    captured_logs: io.StringIO,
) -> None:
    address = unique_email("logcheck")
    new_password = "another long passphrase"
    secrets: list[str] = [PASSWORD, new_password]
    assert (
        browser.post(
            "/api/v1/auth/register", {"email": address, "password": PASSWORD, "display_name": "Log Check"}
        ).status_code
        == 202
    )
    run_jobs(platform)
    verify = token_from(outbox_messages(settings.email_outbox_dir, address)[-1], "/verify-email")
    secrets.append(verify)
    assert browser.post("/api/v1/auth/verify-email", {"token": verify}).status_code == 200
    browser.post("/api/v1/auth/login", {"email": address, "password": "a wrong password entirely"})
    assert browser.login(address).status_code == 200
    secrets.append(browser.client.cookies.get("sw_session") or "")
    secrets.append(browser.csrf or "")

    setup = browser.post("/api/v1/auth/mfa/setup").json()
    secrets.append(setup["secret"])
    authenticator = pyotp.TOTP(setup["secret"])
    enabled = browser.post("/api/v1/auth/mfa/enable", {"password": PASSWORD, "code": authenticator.now()})
    assert enabled.status_code == 200
    browser.csrf = enabled.json()["csrf_token"]
    secrets.extend([browser.csrf, browser.client.cookies.get("sw_session") or ""])
    secrets.extend(enabled.json()["recovery_codes"])

    org = browser.post("/api/v1/orgs", {"name": "Log Check"})
    assert org.status_code == 201, org.text
    key = browser.post(f"/api/v1/orgs/{org.json()['id']}/api-keys", {"name": "k", "scopes": ["read"]})
    secrets.append(key.json()["key"])
    assert (
        browser.client.get(
            f"/api/v1/orgs/{org.json()['id']}/jobs/{uuid.uuid4()}",
            headers={"Authorization": f"Bearer {key.json()['key']}"},
        ).status_code
        == 404
    )

    browser.post("/api/v1/auth/password/forgot", {"email": address})
    run_jobs(platform)
    reset = token_from(outbox_messages(settings.email_outbox_dir, address)[-1], "/reset-password")
    secrets.append(reset)
    assert (
        browser.post(
            "/api/v1/auth/password/reset", {"token": reset, "new_password": new_password}
        ).status_code
        == 200
    )
    browser.post("/api/v1/auth/logout")

    logged = captured_logs.getvalue()
    assert '"logger": "stockwright.access"' in logged  # the capture really saw the application's log lines
    for secret in secrets:
        assert secret
        assert secret not in logged
    assert address not in logged
    assert CLIENT_IP not in logged


def test_email_delivery_failures_keep_addresses_out_of_job_errors_and_logs(
    platform: Platform,
    owner_conn: psycopg.Connection,
    monkeypatch: pytest.MonkeyPatch,
    make_account: Callable[..., Account],
    captured_logs: io.StringIO,
) -> None:
    account = make_account("bounce")

    class Refusing:
        def send(self, message: EmailMessage) -> None:
            raise smtplib.SMTPRecipientsRefused({message.to: (550, f"5.1.1 <{message.to}> unknown".encode())})

    monkeypatch.setattr(handlers, "build_email_backend", lambda settings: Refusing())
    with platform.database.transaction() as db:
        security_notice(db, account.user_id, "password_changed")
    run_jobs(platform)
    row = owner_conn.execute(
        "SELECT error FROM jobs WHERE kind = 'send_email' AND payload ->> 'user_id' = %s",
        (str(account.user_id),),
    ).fetchone()
    assert row is not None
    assert row[0].startswith("EmailJobError: SMTPRecipientsRefused")
    assert account.email not in row[0]
    assert "[address]" in row[0]
    logged = captured_logs.getvalue()
    assert "SMTPRecipientsRefused" in logged
    assert account.email not in logged


def test_account_deletion_logs_nothing_personal(
    make_account: Callable[..., Account], captured_logs: io.StringIO
) -> None:
    leaver = make_account("quiet")
    assert leaver.browser.delete("/api/v1/auth/account", {"password": PASSWORD}).status_code == 202
    logged = captured_logs.getvalue()
    assert leaver.email not in logged
    assert PASSWORD not in logged
    assert error_code(leaver.browser.get("/api/v1/auth/me")) == "not_authenticated"
