"""Organisation data export, organisation deletion (cascade + file cleanup) and account deletion."""

from __future__ import annotations

import csv
import io
import json
import uuid
import zipfile
from collections.abc import Callable
from datetime import date
from pathlib import Path
from typing import TYPE_CHECKING

import psycopg
import pytest
from platform_support import PASSWORD, Account, error_code, message_body, outbox_messages, run_jobs

from stockwright.app.config import Settings
from stockwright.app.context import Platform
from stockwright.app.models import DemandWeekly, ModelVersion, Product, Role
from stockwright.app.services import deletion
from stockwright.app.storage import org_root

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

    assert error_code(analyst.browser.delete(f"/api/v1/orgs/{org_id}", {"confirm_slug": slug})) == "forbidden"
    accepted = owner.browser.delete(f"/api/v1/orgs/{org_id}", {"confirm_slug": slug})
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
