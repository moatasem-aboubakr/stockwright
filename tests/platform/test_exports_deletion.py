"""Organisation data export, organisation deletion (cascade + file cleanup) and account deletion."""

from __future__ import annotations

import csv
import io
import json
import re
import uuid
import zipfile
from collections.abc import Callable
from datetime import date, timedelta
from pathlib import Path
from typing import TYPE_CHECKING

import psycopg
import pytest
from platform_support import (
    PASSWORD,
    Account,
    Browser,
    error_code,
    message_body,
    outbox_messages,
    run_jobs,
)
from psycopg import sql
from sqlalchemy import select
from sqlalchemy.orm import Session

from stockwright.app.config import Settings
from stockwright.app.context import Platform
from stockwright.app.db import utcnow
from stockwright.app.errors import ConflictError
from stockwright.app.models import (
    TENANT_MODELS,
    TENANT_TABLE_NAMES,
    Backtest,
    Base,
    DemandWeekly,
    ForecastRun,
    ForecastValue,
    GateDecision,
    InventorySnapshot,
    Membership,
    ModelVersion,
    MonitorPoint,
    OrderLine,
    OrderProposal,
    Product,
    ProposedOrderLine,
    QuarantineRow,
    Role,
    SupplySettings,
    Upload,
    User,
)
from stockwright.app.services import account, deletion, exports
from stockwright.app.services import members as members_service
from stockwright.app.services.access import OrgAccess, Principal
from stockwright.app.services.audit import Actor
from stockwright.app.services.jobs import enqueue
from stockwright.app.storage import org_root
from stockwright.ml.constants import LEVELS

if TYPE_CHECKING:
    from db_support import TestDatabase


def _seed_tenant_data(platform: Platform, org_id: uuid.UUID, sku: str) -> None:
    with platform.database.tenant_tx(org_id) as db:
        db.add(Product(org_id=org_id, sku=sku, description='=HYPERLINK("http://evil")'))
        db.add(DemandWeekly(org_id=org_id, sku=sku, week=date(2026, 11, 30), quantity=5.0))
        parent = ModelVersion(org_id=org_id, family="naive", data_hash="d", code_version="c")
        db.add(parent)
        db.flush()
        db.add(
            ModelVersion(org_id=org_id, family="ets", data_hash="d", code_version="c", parent_id=parent.id)
        )


def test_export_contains_only_this_orgs_data_and_escapes_formulas(
    make_account: Callable[..., Account], make_org: Callable[..., uuid.UUID], platform: Platform
) -> None:
    owner, rival = make_account("owner"), make_account("rival")
    org_id = make_org(owner, name="Exporter")
    rival_org = make_org(rival, name="Rival")
    _seed_tenant_data(platform, org_id, "OURS-1")
    _seed_tenant_data(platform, rival_org, "THEIRS-1")

    requested = owner.browser.post(f"/api/v1/orgs/{org_id}/export")
    assert requested.status_code == 202
    job_id = requested.json()["id"]
    assert owner.browser.post(f"/api/v1/orgs/{org_id}/export").json()["id"] == job_id  # one at a time
    assert error_code(owner.browser.get(f"/api/v1/orgs/{org_id}/exports/{job_id}")) == "export_not_ready"

    run_jobs(platform)
    job = owner.browser.get(f"/api/v1/orgs/{org_id}/jobs/{job_id}").json()
    assert job["status"] == "succeeded"
    assert job["result"]["rows"]["products"] == 1
    download = owner.browser.get(f"/api/v1/orgs/{org_id}/exports/{job_id}")
    assert download.status_code == 200
    assert download.headers["content-type"] == "application/zip"
    assert "attachment" in download.headers["content-disposition"]

    with zipfile.ZipFile(io.BytesIO(download.content)) as archive:
        names = set(archive.namelist())
        assert {
            "manifest.json",
            "organization.json",
            "members.json",
            "audit_log.json",
            "tables/products.csv",
        } <= names
        manifest = json.loads(archive.read("manifest.json"))
        assert manifest["org_id"] == str(org_id)
        assert manifest["tables"]["model_versions"] == 2
        products = list(csv.DictReader(io.StringIO(archive.read("tables/products.csv").decode())))
        members = json.loads(archive.read("members.json"))
        audit = json.loads(archive.read("audit_log.json"))
        everything = b"".join(archive.read(n) for n in names)
    assert [p["sku"] for p in products] == ["OURS-1"]
    assert products[0]["description"] == '\'=HYPERLINK("http://evil")'
    assert b"THEIRS-1" not in everything
    assert [m["email"] for m in members] == [owner.email]
    assert "export.requested" in {a["action"] for a in audit}


def test_org_deletion_cascades_and_removes_files(
    *,
    make_account: Callable[..., Account],
    make_org: Callable[..., uuid.UUID],
    platform: Platform,
    settings: Settings,
    database: TestDatabase,
    owner_conn: psycopg.Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner, analyst = make_account("owner"), make_account("analyst")
    org_id = make_org(owner, {Role.ANALYST: [analyst]}, name="Doomed")
    _seed_tenant_data(platform, org_id, "SKU-X")
    files = org_root(settings, org_id) / "models"
    files.mkdir(parents=True)
    (files / "model.txt").write_text("tree")
    key = owner.browser.post(f"/api/v1/orgs/{org_id}/api-keys", {"name": "k", "scopes": ["read"]}).json()[
        "key"
    ]
    hooked: list[uuid.UUID] = []
    monkeypatch.setattr(deletion, "_HOOKS", [])
    deletion.register_org_deletion_hook(lambda s, oid: hooked.append(oid))
    slug = owner.browser.get(f"/api/v1/orgs/{org_id}").json()["slug"]

    assert (
        error_code(
            analyst.browser.delete(f"/api/v1/orgs/{org_id}", {"confirm_slug": slug, "password": PASSWORD})
        )
        == "forbidden"
    )
    accepted = owner.browser.delete(f"/api/v1/orgs/{org_id}", {"confirm_slug": slug, "password": PASSWORD})
    assert accepted.status_code == 202
    # Hidden immediately, before the job runs.
    assert error_code(owner.browser.get(f"/api/v1/orgs/{org_id}")) == "org_not_found"
    assert owner.browser.get("/api/v1/orgs").json() == []
    probe = owner.browser.client.get(
        f"/api/v1/orgs/{org_id}/jobs/{uuid.uuid4()}", headers={"Authorization": f"Bearer {key}"}
    )
    assert error_code(probe) == "invalid_api_key"

    run_jobs(platform)
    assert owner_conn.execute("SELECT count(*) FROM organizations WHERE id = %s", (org_id,)).fetchone() == (
        0,
    )
    with psycopg.connect(database.admin_url) as admin:
        for table in (
            "products",
            "demand_weekly",
            "model_versions",
            "memberships",
            "api_keys",
            "subscriptions",
        ):
            count = admin.execute(f"SELECT count(*) FROM {table} WHERE org_id = %s", (org_id,)).fetchone()  # noqa: S608
            assert count == (0,), table
    assert not org_root(settings, org_id).exists()
    assert hooked == [org_id]
    actions = {r[0] for r in owner_conn.execute("SELECT action FROM audit_log WHERE org_id = %s", (org_id,))}
    assert {"org.created", "org.deletion_requested", "org.deleted"} <= actions


def test_account_deletion_requires_ownership_transfer_first(
    make_account: Callable[..., Account], make_org: Callable[..., uuid.UUID]
) -> None:
    owner, viewer = make_account("owner"), make_account("viewer")
    org_id = make_org(owner, {Role.VIEWER: [viewer]})
    wrong = owner.browser.delete("/api/v1/auth/account", {"password": "not my password"})
    assert error_code(wrong) == "invalid_password"
    blocked = owner.browser.delete("/api/v1/auth/account", {"password": PASSWORD})
    assert blocked.status_code == 409
    assert blocked.json()["error"]["details"] == {"org_ids": [str(org_id)]}
    # A non-owner can leave by deleting their account; the organisation is unaffected.
    assert viewer.browser.delete("/api/v1/auth/account", {"password": PASSWORD}).json() == {
        "scheduled_org_deletions": []
    }
    members = owner.browser.get(f"/api/v1/orgs/{org_id}/members").json()
    assert [m["email"] for m in members] == [owner.email]


def test_account_deletion_racing_an_ownership_transfer_keeps_an_owner(
    make_account: Callable[..., Account],
    make_org: Callable[..., uuid.UUID],
    platform: Platform,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """The heir is promoted and the old owner steps down after the deletion started but before it takes the
    organisation's lock: the deletion must see the heir as the sole owner and refuse."""
    old_owner, heir = make_account("old-owner"), make_account("heir")
    org_id = make_org(old_owner, {Role.ADMIN: [heir]})
    real_lock = account.lock_org
    interleaved: list[uuid.UUID] = []

    def transfer_then_lock(db: Session, locked_org: uuid.UUID) -> None:
        if not interleaved:
            interleaved.append(locked_org)
            # The old owner's concurrent requests, each committed in its own transaction.
            for target, role in ((heir, Role.OWNER), (old_owner, Role.ADMIN)):
                with platform.database.transaction() as other:
                    principal = Principal(
                        user=other.get_one(User, old_owner.user_id), session=None, api_key=None, ip=None
                    )
                    access = OrgAccess(org_id=org_id, role=Role.OWNER, principal=principal)
                    members_service.change_role(other, access, target.user_id, role)
        real_lock(db, locked_org)

    monkeypatch.setattr(account, "lock_org", transfer_then_lock)
    with platform.database.transaction() as db:
        user = db.get_one(User, heir.user_id)
        with pytest.raises(ConflictError) as raised:
            account.delete_account(
                db,
                platform,
                user,
                password=PASSWORD,
                code=None,
                recovery_code=None,
                actor=Actor(user_id=user.id),
                now=utcnow(),
            )
    assert interleaved == [org_id]
    assert raised.value.code == "ownership_transfer_required"
    with platform.database.transaction() as db:
        roles = db.execute(
            select(Membership.user_id, Membership.role).where(Membership.org_id == org_id)
        ).all()
    assert sorted((str(u), r) for u, r in roles) == sorted(
        [(str(old_owner.user_id), "admin"), (str(heir.user_id), "owner")]
    )


def test_account_deletion_erases_personal_data_and_schedules_solo_orgs(
    make_account: Callable[..., Account],
    make_org: Callable[..., uuid.UUID],
    platform: Platform,
    settings: Settings,
    owner_conn: psycopg.Connection,
) -> None:
    owner = make_account("leaver")
    org_id = make_org(owner, name="Solo")
    deleted = owner.browser.delete("/api/v1/auth/account", {"password": PASSWORD})
    assert deleted.status_code == 202
    assert deleted.json() == {"scheduled_org_deletions": [str(org_id)]}
    assert error_code(owner.browser.get("/api/v1/auth/me")) == "not_authenticated"
    row = owner_conn.execute(
        "SELECT email, display_name, deleted_at IS NOT NULL, mfa_secret_enc FROM users WHERE id = %s",
        (owner.user_id,),
    ).fetchone()
    assert row == (f"deleted-{owner.user_id}@deleted.invalid", "Deleted user", True, None)
    assert owner.browser.login(owner.email).status_code == 401

    run_jobs(platform)
    assert owner_conn.execute("SELECT count(*) FROM organizations WHERE id = %s", (org_id,)).fetchone() == (
        0,
    )
    # The address is free again.
    reregister = owner.browser.post(
        "/api/v1/auth/register", {"email": owner.email, "password": PASSWORD, "display_name": "Back"}
    )
    assert reregister.status_code == 202
    run_jobs(platform)
    outbox: Path = settings.email_outbox_dir
    assert any("/verify-email#token=" in message_body(m) for m in outbox_messages(outbox, owner.email))


# --- completeness: every tenant table, every platform table holding organisation rows ----------------------

WEEK = date(2026, 11, 30)  # a Monday
# Platform tables with an org_id column; the organisation row itself is in "organizations".
PLATFORM_ORG_TABLES = {t.name for t in Base.metadata.sorted_tables if "org_id" in t.c} - TENANT_TABLE_NAMES
SECRET_COLUMNS = ("password_hash", "mfa_secret_enc", "key_hash", "token_hash", "csrf_hash", "code_hash")
_ADDRESS = re.compile(r"[^\s@\"]+@[^\s@\"]+")


def _seed_every_tenant_table(platform: Platform, org_id: uuid.UUID, tag: str) -> dict[str, int]:
    """Rows in every tenant table; returns the expected row count per table."""
    with platform.database.tenant_tx(org_id) as db:
        upload = Upload(
            org_id=org_id,
            kind="orders",
            filename=f"{tag}.csv",
            sha256=uuid.uuid4().hex * 2,
            size_bytes=10,
            status="accepted",
        )
        db.add(upload)
        db.flush()
        db.add(
            QuarantineRow(
                org_id=org_id, upload_id=upload.id, row_number=1, reason_code="bad_date", raw={"sku": tag}
            )
        )
        db.add(
            OrderLine(
                org_id=org_id,
                upload_id=upload.id,
                order_id=f"{tag}-order",
                sku=tag,
                ordered_at=utcnow(),
                quantity=1.0,
                unit_price=2.0,
                customer_ref="c" * 32,
            )
        )
        db.add(Product(org_id=org_id, sku=tag))
        db.add(DemandWeekly(org_id=org_id, sku=tag, week=WEEK, quantity=5.0))
        db.add(InventorySnapshot(org_id=org_id, sku=tag, as_of=WEEK, on_hand=3.0))
        if db.get(SupplySettings, org_id) is None:
            db.add(SupplySettings(org_id=org_id))
        parent = ModelVersion(org_id=org_id, family="naive", data_hash=tag, code_version="c")
        db.add(parent)
        db.flush()
        child = ModelVersion(
            org_id=org_id, family="ets", data_hash=tag, code_version="c", parent_id=parent.id
        )
        db.add(child)
        db.add(Backtest(org_id=org_id, config={"tag": tag}))
        run = ForecastRun(org_id=org_id, model_version_id=parent.id, origin=WEEK)
        db.add(run)
        db.flush()
        db.add(
            ForecastValue(
                org_id=org_id,
                run_id=run.id,
                sku=tag,
                h=1,
                week=WEEK + timedelta(days=7),
                quantiles=[float(i) for i in range(len(LEVELS))],
            )
        )
        proposal = OrderProposal(org_id=org_id, forecast_run_id=run.id)
        db.add(proposal)
        db.flush()
        db.add(
            ProposedOrderLine(
                org_id=org_id,
                proposal_id=proposal.id,
                sku=tag,
                quantity=1.0,
                order_week=WEEK,
                order_up_to=4.0,
                inventory_position=3.0,
            )
        )
        db.add(
            GateDecision(
                org_id=org_id,
                champion_id=parent.id,
                challenger_id=child.id,
                look=0,
                alpha_k=0.01,
                outcome="keep",
            )
        )
        db.add(MonitorPoint(org_id=org_id, model_version_id=parent.id, week=WEEK, n=1))
    counts = {model.__tablename__: 1 for model in TENANT_MODELS}
    counts[ModelVersion.__tablename__] = 2
    return counts


def _org_files(settings: Settings, org_id: uuid.UUID) -> list[Path]:
    paths = []
    for directory in ("models", "uploads", "exports"):
        target = org_root(settings, org_id) / directory
        target.mkdir(parents=True, exist_ok=True)
        path = target / "file.bin"
        path.write_bytes(b"x")
        paths.append(path)
    return paths


def test_export_covers_every_org_table_and_holds_no_secrets(
    make_account: Callable[..., Account],
    make_org: Callable[..., uuid.UUID],
    platform: Platform,
    owner_conn: psycopg.Connection,
) -> None:
    owner, rival = make_account("owner"), make_account("rival")
    org_id = make_org(owner, name="Complete")
    rival_org = make_org(rival, name="Other")
    expected = _seed_every_tenant_table(platform, org_id, "OURS")
    _seed_every_tenant_table(platform, rival_org, "THEIRS")
    # A new tenant table fails here until it is seeded above, so the export check below cannot miss it.
    assert set(expected) == TENANT_TABLE_NAMES
    # Likewise every platform table holding organisation rows must have an export document.
    assert set(exports.PLATFORM_DOCUMENTS) == PLATFORM_ORG_TABLES | {"organizations"}

    raw_key = owner.browser.post(f"/api/v1/orgs/{org_id}/api-keys", {"name": "k", "scopes": ["read"]}).json()[
        "key"
    ]
    invitee = f"invitee-{uuid.uuid4().hex[:8]}@example.com"
    invited = owner.browser.post(f"/api/v1/orgs/{org_id}/invitations", {"email": invitee, "role": "viewer"})
    assert invited.status_code == 201, invited.text
    job_id = owner.browser.post(f"/api/v1/orgs/{org_id}/export").json()["id"]
    run_jobs(platform)
    job = owner.browser.get(f"/api/v1/orgs/{org_id}/jobs/{job_id}").json()
    assert job["status"] == "succeeded"
    assert job["result"]["expires_at"] > job["finished_at"]
    download = owner.browser.get(f"/api/v1/orgs/{org_id}/exports/{job_id}")
    assert download.status_code == 200

    with zipfile.ZipFile(io.BytesIO(download.content)) as archive:
        names = set(archive.namelist())
        manifest = json.loads(archive.read("manifest.json"))
        assert set(manifest["tables"]) == TENANT_TABLE_NAMES
        for table, count in expected.items():
            rows = list(csv.DictReader(io.StringIO(archive.read(f"tables/{table}.csv").decode())))
            assert len(rows) == count == manifest["tables"][table], table
            assert {row["org_id"] for row in rows} == {str(org_id)}, table
        assert set(exports.PLATFORM_DOCUMENTS.values()) <= names
        assert [i["email"] for i in json.loads(archive.read("invitations.json"))] == [invitee]
        assert job_id in {j["id"] for j in json.loads(archive.read("jobs.json"))}
        assert [k["name"] for k in json.loads(archive.read("api_keys.json"))] == ["k"]
        everything = b"".join(archive.read(name) for name in names)

    assert b"THEIRS" not in everything
    password_hash = owner_conn.execute(
        "SELECT password_hash FROM users WHERE id = %s", (owner.user_id,)
    ).fetchone()
    key_hash = owner_conn.execute("SELECT key_hash FROM api_keys WHERE org_id = %s", (org_id,)).fetchone()
    invite_hash = owner_conn.execute(
        "SELECT token_hash FROM one_time_tokens WHERE org_id = %s", (org_id,)
    ).fetchone()
    assert password_hash is not None
    assert key_hash is not None
    assert invite_hash is not None
    session_token = owner.browser.client.cookies.get("sw_session")
    assert session_token
    assert owner.browser.csrf
    for secret in (password_hash[0], raw_key, session_token, owner.browser.csrf):
        assert secret.encode() not in everything
    for digest in (bytes(key_hash[0]), bytes(invite_hash[0])):
        assert digest not in everything
        assert digest.hex().encode() not in everything
    for column in SECRET_COLUMNS:
        assert column.encode() not in everything, column


def test_org_deletion_removes_every_org_row_and_file_and_scrubs_audit_details(
    *,
    make_account: Callable[..., Account],
    make_org: Callable[..., uuid.UUID],
    platform: Platform,
    settings: Settings,
    database: TestDatabase,
) -> None:
    owner, rival = make_account("owner"), make_account("rival")
    org_id = make_org(owner, name="Erasable Trading Name")
    rival_org = make_org(rival, name="Survivor")
    _seed_every_tenant_table(platform, org_id, "GONE")
    rival_rows = _seed_every_tenant_table(platform, rival_org, "KEPT")
    rival_files = _org_files(settings, rival_org)
    _org_files(settings, org_id)
    invitee = f"invitee-{uuid.uuid4().hex[:8]}@example.com"
    assert (
        owner.browser.post(
            f"/api/v1/orgs/{org_id}/invitations", {"email": invitee, "role": "viewer"}
        ).status_code
        == 201
    )
    renamed = owner.browser.patch(f"/api/v1/orgs/{org_id}", {"name": "Renamed Trading Name"})
    assert renamed.status_code == 200, renamed.text
    slug = renamed.json()["slug"]
    assert (
        owner.browser.delete(
            f"/api/v1/orgs/{org_id}", {"confirm_slug": slug, "password": PASSWORD}
        ).status_code
        == 202
    )

    # Batches of one row exercise the batched purge that runs before the final cascade.
    result = deletion.delete_organization(
        platform.database, settings.model_copy(update={"retention_batch_size": 1}), org_id
    )
    assert result["rows_deleted"] is True
    assert result["tenant_rows_purged"] > 0
    assert result["audit_entries_scrubbed"] > 0
    run_jobs(platform)  # the queued delete_org job finds nothing left and succeeds (idempotent)

    with psycopg.connect(database.admin_url) as admin:
        for table in sorted((TENANT_TABLE_NAMES | PLATFORM_ORG_TABLES) - {"audit_log"}):
            query = sql.SQL("SELECT count(*) FROM {} WHERE org_id = %s").format(sql.Identifier(table))
            assert admin.execute(query, (org_id,)).fetchone() == (0,), table
            if table in rival_rows:
                assert admin.execute(query, (rival_org,)).fetchone() == (rival_rows[table],), table
        assert admin.execute("SELECT count(*) FROM organizations WHERE id = %s", (org_id,)).fetchone() == (0,)
        assert admin.execute(
            "SELECT status FROM jobs WHERE kind = 'delete_org' AND payload ->> 'org_id' = %s", (str(org_id),)
        ).fetchall() == [("succeeded",)]
        entries = admin.execute(
            "SELECT action, details::text FROM audit_log WHERE org_id = %s ORDER BY id", (org_id,)
        ).fetchall()
    assert not org_root(settings, org_id).exists()
    assert all(path.exists() for path in rival_files)

    actions = [action for action, _ in entries]
    for expected_action in (
        "org.created",
        "org.updated",
        "invitation.created",
        "org.deletion_requested",
        "org.deleted",
    ):
        assert expected_action in actions
    for action, details in entries:
        assert not _ADDRESS.search(details), (action, details)
        assert "Trading Name" not in details, (action, details)
    by_action = dict(entries)
    assert json.loads(by_action["org.updated"]) == {"redacted": "org_deleted"}
    assert set(json.loads(by_action["org.deletion_requested"])) == {"job_id", "reason"}


def test_audit_details_scrub_is_refused_for_a_live_organisation(
    make_account: Callable[..., Account], make_org: Callable[..., uuid.UUID], database: TestDatabase
) -> None:
    org_id = make_org(make_account("owner"), name="Alive")
    with psycopg.connect(database.app_url) as conn, pytest.raises(psycopg.errors.ObjectInUse):
        conn.execute("SELECT stockwright_scrub_deleted_org_audit(%s, 10)", (org_id,))


def test_account_deletion_cancels_and_redacts_the_users_email_jobs(
    make_account: Callable[..., Account],
    new_browser: Callable[[], Browser],
    platform: Platform,
    owner_conn: psycopg.Connection,
) -> None:
    leaver = make_account("leaver")
    anonymous = new_browser()
    assert anonymous.post("/api/v1/auth/password/forgot", {"email": leaver.email}).status_code == 202
    with platform.database.transaction() as db:
        finished = enqueue(
            db,
            "send_email",
            org_id=None,
            payload={"template": "security_notice", "user_id": str(leaver.user_id)},
        ).id
    owner_conn.execute("UPDATE jobs SET status = 'succeeded', finished_at = now() WHERE id = %s", (finished,))
    queued = owner_conn.execute(
        "SELECT id FROM jobs WHERE kind = 'send_email' AND status = 'queued' AND payload ->> 'email' = %s",
        (leaver.email,),
    ).fetchall()
    assert len(queued) == 1

    assert leaver.browser.delete("/api/v1/auth/account", {"password": PASSWORD}).status_code == 202
    rows = dict(
        owner_conn.execute(
            "SELECT id, (status, payload) FROM jobs WHERE id = ANY(%s)", ([queued[0][0], finished],)
        ).fetchall()
    )
    status, payload = rows[queued[0][0]]
    assert status == "cancelled"
    assert set(json.loads(payload) if isinstance(payload, str) else payload) == {"template", "redacted_at"}
    status, payload = rows[finished]
    assert status == "succeeded"
    assert "user_id" not in (json.loads(payload) if isinstance(payload, str) else payload)
    leftovers = owner_conn.execute(
        "SELECT count(*) FROM jobs WHERE payload::text ILIKE %s OR payload::text LIKE %s",
        (f"%{leaver.email}%", f"%{leaver.user_id}%"),
    ).fetchone()
    assert leftovers == (0,)
    assert run_jobs(platform) == 0  # the cancelled job is never sent
