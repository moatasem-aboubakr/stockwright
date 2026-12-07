"""API keys: one-time disclosure, scopes, organisation binding and revocation."""

from __future__ import annotations

import uuid
from collections.abc import Callable

import psycopg
from platform_support import Account, Browser, error_code


def _create(owner: Account, org_id: uuid.UUID, scopes: list[str]) -> dict[str, str]:
    response = owner.browser.post(
        f"/api/v1/orgs/{org_id}/api-keys", {"name": "+".join(scopes), "scopes": scopes}
    )
    assert response.status_code == 201, response.text
    body: dict[str, str] = response.json()
    return body


def _bearer(key: str) -> dict[str, str]:
    return {"Authorization": f"Bearer {key}"}


def test_api_key_lifecycle(
    make_account: Callable[..., Account],
    make_org: Callable[..., uuid.UUID],
    new_browser: Callable[[], Browser],
    owner_conn: psycopg.Connection,
) -> None:
    owner, stranger = make_account("owner"), make_account("stranger")
    org_id = make_org(owner)
    other_org = make_org(stranger, name="Other")
    owner_conn.execute("UPDATE organizations SET plan = 'team' WHERE id = %s", (org_id,))
    reader = _create(owner, org_id, ["read"])
    ingester = _create(owner, org_id, ["ingest:write"])
    assert reader["key"].startswith(f"sw_{reader['prefix']}_")
    listed = owner.browser.get(f"/api/v1/orgs/{org_id}/api-keys").json()
    assert {k["prefix"] for k in listed} == {reader["prefix"], ingester["prefix"]}
    assert all("key" not in k for k in listed)
    stored = owner_conn.execute("SELECT key_hash FROM api_keys WHERE id = %s", (reader["id"],)).fetchone()
    assert stored is not None
    assert reader["key"].split("_", 2)[2].encode() not in bytes(stored[0])

    job_id = owner.browser.post(f"/api/v1/orgs/{org_id}/export").json()["id"]
    machine = new_browser()  # no cookies: a script
    job_path = f"/api/v1/orgs/{org_id}/jobs/{job_id}"
    ok = machine.client.get(job_path, headers=_bearer(reader["key"]))
    assert ok.status_code == 200
    assert ok.json()["kind"] == "export_org"
    assert error_code(machine.client.get(job_path, headers=_bearer(ingester["key"]))) == "insufficient_scope"
    foreign = machine.client.get(f"/api/v1/orgs/{other_org}/jobs/{job_id}", headers=_bearer(reader["key"]))
    assert error_code(foreign) == "org_not_found"
    session_only = machine.client.get(f"/api/v1/orgs/{org_id}/members", headers=_bearer(reader["key"]))
    assert error_code(session_only) == "session_required"
    # Unsafe API-key requests are not subject to the browser Origin check (they still need authorisation).
    unsafe = machine.client.post(f"/api/v1/orgs/{org_id}/export", headers=_bearer(reader["key"]))
    assert error_code(unsafe) == "session_required"
    last_used = owner_conn.execute(
        "SELECT last_used_at FROM api_keys WHERE id = %s", (reader["id"],)
    ).fetchone()
    assert last_used is not None
    assert last_used[0] is not None

    assert owner.browser.delete(f"/api/v1/orgs/{org_id}/api-keys/{reader['id']}").status_code == 204
    assert error_code(machine.client.get(job_path, headers=_bearer(reader["key"]))) == "invalid_api_key"
    actions = [
        r[0]
        for r in owner_conn.execute(
            "SELECT action FROM audit_log WHERE org_id = %s AND action LIKE 'api_key.%%' ORDER BY id",
            (org_id,),
        )
    ]
    assert actions == ["api_key.created", "api_key.created", "api_key.revoked"]


def test_invalid_credentials_never_fall_back_to_the_cookie(
    make_account: Callable[..., Account], make_org: Callable[..., uuid.UUID]
) -> None:
    owner = make_account()
    org_id = make_org(owner)
    key = _create(owner, org_id, ["read"])["key"]
    prefix, secret = key.split("_", 2)[1:]
    wrong_secret = f"sw_{prefix}_{'A' * len(secret)}"
    job_path = f"/api/v1/orgs/{org_id}/jobs/{uuid.uuid4()}"
    for header in (f"Bearer {wrong_secret}", "Bearer sw_garbage", "Basic dXNlcjpwYXNz", "Bearer "):
        response = owner.browser.get(job_path, headers={"Authorization": header})
        assert response.status_code == 401, header
        assert error_code(response) == "invalid_api_key"


def test_keys_need_at_least_one_known_scope(
    make_account: Callable[..., Account], make_org: Callable[..., uuid.UUID]
) -> None:
    owner = make_account()
    org_id = make_org(owner)
    for scopes in ([], ["admin"]):
        response = owner.browser.post(f"/api/v1/orgs/{org_id}/api-keys", {"name": "bad", "scopes": scopes})
        assert response.status_code == 422
