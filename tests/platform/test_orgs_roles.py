"""Organisations, the role matrix of ARCHITECTURE §5.1, ownership rules, invitations and plan limits."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import psycopg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from platform_support import (
    CLIENT_IP,
    ORIGIN,
    PASSWORD,
    Account,
    Browser,
    error_code,
    outbox_messages,
    run_jobs,
    token_from,
    unique_email,
)

from stockwright.app.context import Platform
from stockwright.app.db import utcnow
from stockwright.app.models import Membership, Role, User


@dataclass
class RoleOrg:
    org_id: uuid.UUID
    browsers: dict[str, Browser]  # role name or "outsider" -> signed-in browser


@pytest.fixture(scope="module")
def role_org(app: FastAPI, platform: Platform, database: Any) -> Iterator[RoleOrg]:
    """One business-plan organisation with a member of every role, plus a signed-in outsider."""
    clients: list[TestClient] = []
    browsers: dict[str, Browser] = {}
    with platform.database.transaction() as db:
        users = {
            label: User(
                email=unique_email(label),
                password_hash=platform.passwords.hash(PASSWORD),
                display_name=label,
                email_verified_at=utcnow(),
            )
            for label in ("owner", "admin", "analyst", "viewer", "outsider")
        }
        db.add_all(users.values())
    for label, user in users.items():
        client = TestClient(app, base_url=ORIGIN, client=(CLIENT_IP, 50000))
        clients.append(client)
        browser = Browser(client)
        assert browser.login(user.email).status_code == 200
        browsers[label] = browser
    created = browsers["owner"].post("/api/v1/orgs", {"name": "Matrix Ltd"})
    org_id = uuid.UUID(created.json()["id"])
    with platform.database.transaction() as db:
        for role in (Role.ADMIN, Role.ANALYST, Role.VIEWER):
            db.add(Membership(org_id=org_id, user_id=users[role.value].id, role=role.value))
    with psycopg.connect(database.owner_url, autocommit=True) as conn:
        conn.execute("UPDATE organizations SET plan = 'business' WHERE id = %s", (org_id,))
    yield RoleOrg(org_id=org_id, browsers=browsers)
    for client in clients:
        client.close()


@dataclass(frozen=True)
class Case:
    method: str
    path: str
    minimum: Role
    allowed_status: int
    body: Callable[[], Any] | None = None
    allowed_code: str | None = None


CASES = [
    Case("GET", "/orgs/{org}", Role.VIEWER, 200),
    Case("GET", "/orgs/{org}/members", Role.VIEWER, 200),
    Case("GET", "/orgs/{org}/jobs/" + str(uuid.uuid4()), Role.VIEWER, 404, allowed_code="job_not_found"),
    Case("PATCH", "/orgs/{org}", Role.ADMIN, 200, body=lambda: {"name": "Matrix Ltd"}),
    Case("GET", "/orgs/{org}/invitations", Role.ADMIN, 200),
    Case(
        "POST",
        "/orgs/{org}/invitations",
        Role.ADMIN,
        201,
        body=lambda: {"email": unique_email(), "role": "viewer"},
    ),
    Case("GET", "/orgs/{org}/api-keys", Role.ADMIN, 200),
    Case("POST", "/orgs/{org}/api-keys", Role.ADMIN, 201, body=lambda: {"name": "ci", "scopes": ["read"]}),
    Case("GET", "/orgs/{org}/audit", Role.ADMIN, 200),
    Case("GET", "/orgs/{org}/billing", Role.ADMIN, 200),
    Case(
        "POST",
        "/orgs/{org}/billing/checkout",
        Role.OWNER,
        503,
        body=lambda: {"plan": "team"},
        allowed_code="billing_unavailable",
    ),
    Case("POST", "/orgs/{org}/billing/portal", Role.OWNER, 503, allowed_code="billing_unavailable"),
    Case("POST", "/orgs/{org}/export", Role.OWNER, 202),
    Case(
        "DELETE",
        "/orgs/{org}",
        Role.OWNER,
        400,
        body=lambda: {"confirm_slug": "not-it", "password": PASSWORD},
        allowed_code="confirmation_mismatch",
    ),
]
ROLES = ["owner", "admin", "analyst", "viewer"]


@pytest.mark.parametrize("role", ROLES)
@pytest.mark.parametrize("case", CASES, ids=lambda c: f"{c.method} {c.path.split('/', 3)[-1]}")
def test_role_matrix(role_org: RoleOrg, case: Case, role: str) -> None:
    browser = role_org.browsers[role]
    path = "/api/v1" + case.path.format(org=role_org.org_id)
    response = browser.client.request(
        case.method, path, json=case.body() if case.body else None, headers=browser._headers(None)
    )
    if Role(role).at_least(case.minimum):
        assert response.status_code == case.allowed_status, response.text
        if case.allowed_code:
            assert error_code(response) == case.allowed_code
    else:
        assert response.status_code == 403, response.text
        assert error_code(response) == "forbidden"


@pytest.mark.parametrize("case", CASES, ids=lambda c: f"{c.method} {c.path.split('/', 3)[-1]}")
def test_outsiders_cannot_tell_the_organisation_exists(role_org: RoleOrg, case: Case) -> None:
    browser = role_org.browsers["outsider"]
    path = "/api/v1" + case.path.format(org=role_org.org_id)
    response = browser.client.request(
        case.method, path, json=case.body() if case.body else None, headers=browser._headers(None)
    )
    assert response.status_code == 404
    assert error_code(response) == "org_not_found"


def test_org_listing_shows_each_members_role(role_org: RoleOrg) -> None:
    for role in ROLES:
        [org] = [
            o for o in role_org.browsers[role].get("/api/v1/orgs").json() if o["id"] == str(role_org.org_id)
        ]
        assert org["role"] == role
    assert role_org.browsers["outsider"].get("/api/v1/orgs").json() == []


def _member_path(org_id: uuid.UUID, account: Account) -> str:
    return f"/api/v1/orgs/{org_id}/members/{account.user_id}"


def test_the_last_owner_cannot_leave_or_be_demoted(
    make_account: Callable[..., Account], make_org: Callable[..., uuid.UUID]
) -> None:
    owner, admin = make_account("owner"), make_account("admin")
    org_id = make_org(owner, {Role.ADMIN: [admin]})
    assert error_code(owner.browser.patch(_member_path(org_id, owner), {"role": "admin"})) == "last_owner"
    assert error_code(owner.browser.delete(_member_path(org_id, owner))) == "last_owner"


def test_admins_cannot_touch_ownership(
    make_account: Callable[..., Account], make_org: Callable[..., uuid.UUID]
) -> None:
    owner, admin, analyst = make_account("owner"), make_account("admin"), make_account("analyst")
    org_id = make_org(owner, {Role.ADMIN: [admin], Role.ANALYST: [analyst]})
    assert error_code(admin.browser.patch(_member_path(org_id, analyst), {"role": "owner"})) == "forbidden"
    assert error_code(admin.browser.patch(_member_path(org_id, owner), {"role": "viewer"})) == "forbidden"
    assert error_code(admin.browser.delete(_member_path(org_id, owner))) == "forbidden"
    invite = admin.browser.post(
        f"/api/v1/orgs/{org_id}/invitations", {"email": unique_email(), "role": "owner"}
    )
    assert error_code(invite) == "forbidden"
    assert admin.browser.patch(_member_path(org_id, analyst), {"role": "viewer"}).json() == {"role": "viewer"}


def test_ownership_transfer(make_account: Callable[..., Account], make_org: Callable[..., uuid.UUID]) -> None:
    owner, admin = make_account("owner"), make_account("admin")
    org_id = make_org(owner, {Role.ADMIN: [admin]})
    assert owner.browser.patch(_member_path(org_id, admin), {"role": "owner"}).status_code == 200
    assert owner.browser.patch(_member_path(org_id, owner), {"role": "admin"}).status_code == 200
    # The new sole owner is now protected, and the former owner lost owner-only powers.
    assert error_code(admin.browser.patch(_member_path(org_id, admin), {"role": "viewer"})) == "last_owner"
    assert error_code(owner.browser.post(f"/api/v1/orgs/{org_id}/export")) == "forbidden"


def test_member_removal_rules(
    make_account: Callable[..., Account], make_org: Callable[..., uuid.UUID]
) -> None:
    owner, analyst, viewer = make_account("owner"), make_account("analyst"), make_account("viewer")
    org_id = make_org(owner, {Role.ANALYST: [analyst], Role.VIEWER: [viewer]})
    assert error_code(analyst.browser.delete(_member_path(org_id, viewer))) == "forbidden"
    assert viewer.browser.delete(_member_path(org_id, viewer)).status_code == 204  # leaving is always allowed
    assert error_code(viewer.browser.get(f"/api/v1/orgs/{org_id}")) == "org_not_found"
    assert owner.browser.delete(_member_path(org_id, analyst)).status_code == 204
    assert error_code(owner.browser.delete(_member_path(org_id, analyst))) == "member_not_found"


def test_invitation_journey(
    make_account: Callable[..., Account],
    make_org: Callable[..., uuid.UUID],
    platform: Platform,
    settings: Any,
    owner_conn: psycopg.Connection,
) -> None:
    owner, invitee, impostor = make_account("owner"), make_account("invitee"), make_account("impostor")
    org_id = make_org(owner)
    created = owner.browser.post(
        f"/api/v1/orgs/{org_id}/invitations", {"email": invitee.email, "role": "analyst"}
    )
    assert created.status_code == 201
    run_jobs(platform)
    outbox: Path = settings.email_outbox_dir
    [message] = outbox_messages(outbox, invitee.email)
    assert "Acme" in message["Subject"]
    token = token_from(message, "/invitations/accept")

    mismatch = impostor.browser.post("/api/v1/invitations/accept", {"token": token})
    assert error_code(mismatch) == "invitation_email_mismatch"
    accepted = invitee.browser.post("/api/v1/invitations/accept", {"token": token})
    assert accepted.status_code == 200
    assert accepted.json()["id"] == str(org_id)
    members = {m["email"]: m["role"] for m in owner.browser.get(f"/api/v1/orgs/{org_id}/members").json()}
    assert members[invitee.email] == "analyst"
    assert error_code(invitee.browser.post("/api/v1/invitations/accept", {"token": token})) == "invalid_token"
    stored = owner_conn.execute(
        "SELECT token_hash FROM one_time_tokens WHERE email = %s", (invitee.email,)
    ).fetchone()
    assert stored is not None
    assert token.encode() not in bytes(stored[0])


def test_revoked_or_expired_invitations_cannot_be_accepted(
    make_account: Callable[..., Account],
    make_org: Callable[..., uuid.UUID],
    platform: Platform,
    settings: Any,
    owner_conn: psycopg.Connection,
) -> None:
    owner, first, second = make_account("owner"), make_account("first"), make_account("second")
    org_id = make_org(owner)
    owner_conn.execute("UPDATE organizations SET plan = 'team' WHERE id = %s", (org_id,))
    revoked = owner.browser.post(
        f"/api/v1/orgs/{org_id}/invitations", {"email": first.email, "role": "viewer"}
    )
    owner.browser.post(f"/api/v1/orgs/{org_id}/invitations", {"email": second.email, "role": "viewer"})
    run_jobs(platform)
    outbox: Path = settings.email_outbox_dir
    revoked_token = token_from(outbox_messages(outbox, first.email)[0], "/invitations/accept")
    expired_token = token_from(outbox_messages(outbox, second.email)[0], "/invitations/accept")
    assert (
        owner.browser.delete(f"/api/v1/orgs/{org_id}/invitations/{revoked.json()['id']}").status_code == 204
    )
    owner_conn.execute(
        "UPDATE one_time_tokens SET expires_at = now() - interval '1 minute' WHERE email = %s",
        (second.email,),
    )
    assert (
        error_code(first.browser.post("/api/v1/invitations/accept", {"token": revoked_token}))
        == "invalid_token"
    )
    assert (
        error_code(second.browser.post("/api/v1/invitations/accept", {"token": expired_token}))
        == "invalid_token"
    )
    assert owner.browser.get(f"/api/v1/orgs/{org_id}/invitations").json() == []


def test_invitations_do_not_outlive_the_inviters_authority(
    make_account: Callable[..., Account],
    make_org: Callable[..., uuid.UUID],
    platform: Platform,
    settings: Any,
    owner_conn: psycopg.Connection,
) -> None:
    owner, co_owner, admin = make_account("owner"), make_account("co-owner"), make_account("admin")
    as_owner, as_analyst, as_viewer = make_account("x"), make_account("y"), make_account("z")
    org_id = make_org(owner, {Role.OWNER: [co_owner], Role.ADMIN: [admin]})
    owner_conn.execute("UPDATE organizations SET plan = 'business' WHERE id = %s", (org_id,))
    invitations = f"/api/v1/orgs/{org_id}/invitations"
    for inviter, invitee, role in (
        (co_owner, as_owner, "owner"),
        (co_owner, as_analyst, "analyst"),
        (admin, as_viewer, "viewer"),
    ):
        assert inviter.browser.post(invitations, {"email": invitee.email, "role": role}).status_code == 201
    run_jobs(platform)
    outbox: Path = settings.email_outbox_dir
    tokens = {
        account.email: token_from(outbox_messages(outbox, account.email)[0], "/invitations/accept")
        for account in (as_owner, as_analyst, as_viewer)
    }
    # The co-owner is demoted to admin and the admin is removed after inviting.
    assert owner.browser.patch(_member_path(org_id, co_owner), {"role": "admin"}).status_code == 200
    assert owner.browser.delete(_member_path(org_id, admin)).status_code == 204

    def accept(account: Account) -> Any:
        return account.browser.post("/api/v1/invitations/accept", {"token": tokens[account.email]})

    assert error_code(accept(as_owner)) == "invalid_token"  # an admin can no longer grant ownership
    assert error_code(accept(as_viewer)) == "invalid_token"  # the inviter is no longer a member
    assert accept(as_analyst).status_code == 200  # an admin may still grant a non-owner role
    members = {m["email"]: m["role"] for m in owner.browser.get(f"/api/v1/orgs/{org_id}/members").json()}
    assert as_owner.email not in members
    assert as_viewer.email not in members
    assert members[as_analyst.email] == "analyst"


def test_free_plan_limits_members_and_api_keys(
    make_account: Callable[..., Account], make_org: Callable[..., uuid.UUID]
) -> None:
    owner = make_account("owner")
    org_id = make_org(owner)
    first = owner.browser.post(
        f"/api/v1/orgs/{org_id}/invitations", {"email": unique_email(), "role": "viewer"}
    )
    assert first.status_code == 201
    second = owner.browser.post(
        f"/api/v1/orgs/{org_id}/invitations", {"email": unique_email(), "role": "viewer"}
    )
    assert second.status_code == 403
    assert second.json()["error"] == {
        "code": "plan_limit_exceeded",
        "message": "Your plan allows 2 members; upgrade to add more.",
        "details": {"entitlement": "members", "limit": 2, "current": 2, "requested": 1},
    }
    already = owner.browser.post(
        f"/api/v1/orgs/{org_id}/invitations", {"email": owner.email, "role": "viewer"}
    )
    assert error_code(already) == "already_member"

    keys = f"/api/v1/orgs/{org_id}/api-keys"
    assert owner.browser.post(keys, {"name": "one", "scopes": ["read"]}).status_code == 201
    assert error_code(owner.browser.post(keys, {"name": "two", "scopes": ["read"]})) == "plan_limit_exceeded"


def test_org_slugs_are_unique_and_derived_from_names(make_account: Callable[..., Account]) -> None:
    owner = make_account()
    first = owner.browser.post("/api/v1/orgs", {"name": "Café Ünïcode & Co"}).json()
    second = owner.browser.post("/api/v1/orgs", {"name": "Café Ünïcode & Co"}).json()
    assert first["slug"].startswith("cafe-unicode-co")
    assert second["slug"] != first["slug"]
    assert second["slug"].startswith("cafe-unicode-co-")
    assert first["role"] == "owner"
    assert first["plan"] == "free"
