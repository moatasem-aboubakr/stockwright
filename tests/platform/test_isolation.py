"""Cross-tenant isolation at the API layer: another organisation's resources are indistinguishable from
missing ones."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass

import psycopg
import pytest
from platform_support import Account, error_code, unique_email


@dataclass
class Tenants:
    alice: Account
    org_a: uuid.UUID
    bob: Account
    org_b: uuid.UUID
    b_member: Account
    b_job: str
    b_key: str
    b_invitation: str


@pytest.fixture
def tenants(
    make_account: Callable[..., Account], make_org: Callable[..., uuid.UUID], owner_conn: psycopg.Connection
) -> Tenants:
    alice, bob, b_member = make_account("alice"), make_account("bob"), make_account("bmember")
    org_a = make_org(alice, name="Alpha")
    org_b = make_org(bob, name="Beta")
    owner_conn.execute("UPDATE organizations SET plan = 'team' WHERE id = %s", (org_b,))
    owner_conn.execute(
        "INSERT INTO memberships (org_id, user_id, role) VALUES (%s, %s, 'viewer')", (org_b, b_member.user_id)
    )
    job = bob.browser.post(f"/api/v1/orgs/{org_b}/export").json()["id"]
    key = bob.browser.post(f"/api/v1/orgs/{org_b}/api-keys", {"name": "b", "scopes": ["read"]}).json()["id"]
    invitation = bob.browser.post(
        f"/api/v1/orgs/{org_b}/invitations", {"email": unique_email(), "role": "viewer"}
    ).json()["id"]
    return Tenants(alice, org_a, bob, org_b, b_member, job, key, invitation)


def test_direct_access_to_another_org_is_404(tenants: Tenants) -> None:
    alice, b = tenants.alice.browser, tenants.org_b
    for path in (
        f"/api/v1/orgs/{b}",
        f"/api/v1/orgs/{b}/members",
        f"/api/v1/orgs/{b}/api-keys",
        f"/api/v1/orgs/{b}/audit",
        f"/api/v1/orgs/{b}/billing",
        f"/api/v1/orgs/{b}/jobs/{tenants.b_job}",
        f"/api/v1/orgs/{b}/exports/{tenants.b_job}",
    ):
        response = alice.get(path)
        assert response.status_code == 404, path
        assert error_code(response) == "org_not_found"


def test_foreign_ids_under_own_org_are_404(tenants: Tenants) -> None:
    alice, a = tenants.alice.browser, tenants.org_a
    assert error_code(alice.get(f"/api/v1/orgs/{a}/jobs/{tenants.b_job}")) == "job_not_found"
    assert error_code(alice.get(f"/api/v1/orgs/{a}/exports/{tenants.b_job}")) == "job_not_found"
    assert error_code(alice.delete(f"/api/v1/orgs/{a}/api-keys/{tenants.b_key}")) == "api_key_not_found"
    assert (
        error_code(alice.delete(f"/api/v1/orgs/{a}/invitations/{tenants.b_invitation}"))
        == "invitation_not_found"
    )
    member = f"/api/v1/orgs/{a}/members/{tenants.b_member.user_id}"
    assert error_code(alice.patch(member, {"role": "admin"})) == "member_not_found"
    assert error_code(alice.delete(member)) == "member_not_found"


def test_foreign_resources_are_untouched(tenants: Tenants) -> None:
    tenants.alice.browser.delete(f"/api/v1/orgs/{tenants.org_a}/api-keys/{tenants.b_key}")
    keys = tenants.bob.browser.get(f"/api/v1/orgs/{tenants.org_b}/api-keys").json()
    assert [k["revoked_at"] for k in keys] == [None]
    members = tenants.bob.browser.get(f"/api/v1/orgs/{tenants.org_b}/members").json()
    assert {m["role"] for m in members} == {"owner", "viewer"}
    pending = tenants.bob.browser.get(f"/api/v1/orgs/{tenants.org_b}/invitations").json()
    assert [p["id"] for p in pending] == [tenants.b_invitation]


def test_audit_log_only_lists_the_orgs_own_entries(tenants: Tenants) -> None:
    entries = tenants.alice.browser.get(f"/api/v1/orgs/{tenants.org_a}/audit").json()["entries"]
    assert entries
    assert all(e["action"] in {"org.created"} for e in entries)
