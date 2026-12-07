"""Authorisation matrix over every mounted route (SECURITY_TESTING.md AUTHZ-01, AUTHZ-02).

Every route the API router mounts must appear in ``security_support.EXPECTED`` (written from ARCHITECTURE §5
and §5.1); each route is then called by nine principals: owner, admin, analyst, viewer, a signed-in
non-member, an anonymous browser, a read key, an ingest key and another organisation's read key.

Allowed calls use ids that do not exist and empty bodies, so they reach the endpoint (404
``<thing>_not_found``, 409 or 422) without changing anything; refused calls must fail with the refusal the
matrix prescribes.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator

import pytest
from fastapi import FastAPI
from security_support import (
    API,
    EXPECTED,
    Member,
    Principal,
    World,
    create_user,
    error_code_or_none,
    expectation,
    fill,
    mounted_routes,
    path_params,
    refused,
    send,
)

from stockwright.app.context import Platform
from stockwright.app.models import Membership, Role

ROUTES = mounted_routes()


@pytest.fixture(scope="module")
def world(app: FastAPI, platform: Platform) -> Iterator[World]:
    people = {
        p: create_user(platform, p.value)
        for p in (Principal.OWNER, Principal.ADMIN, Principal.ANALYST, Principal.VIEWER, Principal.OUTSIDER)
    }
    staging = World(
        app=app, platform=platform, org_id=uuid.uuid4(), other_org_id=uuid.uuid4(), members=people, keys={}
    )
    owner = staging.caller(Principal.OWNER)
    outsider = staging.caller(Principal.OUTSIDER)
    org_id = uuid.UUID(owner.post(f"{API}/orgs", {"name": "Matrix"}).json()["id"])
    other_org_id = uuid.UUID(outsider.post(f"{API}/orgs", {"name": "Elsewhere"}).json()["id"])
    with platform.database.transaction() as db:
        for principal in (Principal.ADMIN, Principal.ANALYST, Principal.VIEWER):
            db.add(Membership(org_id=org_id, user_id=people[principal].user_id, role=principal.value))
    # The free plan allows one API key; the operator grants a larger plan as a verified webhook would.
    with platform.database.engine.begin() as conn:
        conn.exec_driver_sql("UPDATE organizations SET plan = 'team' WHERE id = %s", (str(org_id),))

    def key(browser: object, target: uuid.UUID, scopes: list[str]) -> str:
        response = send(
            browser, "POST", f"{API}/orgs/{target}/api-keys", {"name": "+".join(scopes), "scopes": scopes}
        )  # type: ignore[arg-type]
        assert response.status_code == 201, response.text
        return str(response.json()["key"])

    keys = {
        Principal.READ_KEY: key(owner, org_id, ["read"]),
        Principal.INGEST_KEY: key(owner, org_id, ["ingest:write"]),
        Principal.FOREIGN_READ_KEY: key(outsider, other_org_id, ["read"]),
    }
    staging.close()
    built = World(
        app=app, platform=platform, org_id=org_id, other_org_id=other_org_id, members=people, keys=keys
    )
    yield built
    built.close()


def _values(world: World) -> dict[str, str]:
    """Path values: the world's organisation, and ids that exist nowhere (no side effects when allowed)."""
    values = {
        name: str(uuid.uuid4())
        for name in (
            "session_id",
            "user_id",
            "invitation_id",
            "job_id",
            "key_id",
            "upload_id",
            "backtest_id",
            "model_id",
            "run_id",
            "proposal_id",
        )
    }
    values["org_id"] = str(world.org_id)
    values["sku"] = "NO-SUCH-SKU/with slash"
    return values


def _body(method: str) -> object:
    return {} if method in ("POST", "PUT", "PATCH", "DELETE") else None


def test_every_mounted_route_is_in_the_matrix() -> None:
    mounted = set(ROUTES)
    assert len(mounted) == len(ROUTES), "a route is mounted twice"
    assert mounted - set(EXPECTED) == set(), "routes without an authorisation expectation"
    assert set(EXPECTED) - mounted == set(), "expectations for routes that are not mounted"


def test_the_openapi_document_lists_the_same_routes(app: FastAPI) -> None:
    documented = {
        (method.upper(), path.removeprefix(API).replace("{sku}", "{sku:path}"))
        for path, operations in app.openapi()["paths"].items()
        for method in operations
    }
    # /metrics is deliberately excluded from the schema (internal scrape endpoint).
    assert documented | {("GET", "/metrics")} == set(EXPECTED)


@pytest.mark.parametrize("principal", list(Principal), ids=lambda p: p.value)
@pytest.mark.parametrize("route", ROUTES, ids=lambda r: f"{r[0]} {r[1]}")
def test_route_matrix(world: World, route: tuple[str, str], principal: Principal) -> None:
    method, template = route
    caller = world.caller(principal)
    response = send(caller, method, fill(template, _values(world)), _body(method))
    refusal = expectation(EXPECTED[route], principal)
    detail = (principal.value, method, template, response.status_code, response.text[:300])
    if refusal is None:
        assert not refused(response), detail
        # Reaching the endpoint is the point; without Stripe keys checkout and portal answer 503.
        assert response.status_code < 500 or error_code_or_none(response) == "billing_unavailable", detail
    else:
        assert response.status_code in (400, 401, 403, 404, 503), detail
        assert error_code_or_none(response) in refusal, detail


def test_org_routes_answer_outsiders_exactly_like_a_missing_organisation(world: World) -> None:
    """A non-member cannot tell an existing organisation from a random id (same status and body)."""
    outsider = world.caller(Principal.OUTSIDER)
    for method, template in ROUTES:
        if "org_id" not in path_params(template) or EXPECTED[(method, template)].role is None:
            continue
        real = send(outsider, method, fill(template, _values(world)), _body(method))
        missing = send(
            outsider, method, fill(template, _values(world) | {"org_id": str(uuid.uuid4())}), _body(method)
        )
        assert (real.status_code, real.json()) == (missing.status_code, missing.json()), (method, template)


def test_members_list_matches_the_matrix_world(world: World) -> None:
    owner = world.caller(Principal.OWNER)
    roles = {m["role"] for m in owner.get(f"{API}/orgs/{world.org_id}/members").json()}
    assert roles == {r.value for r in (Role.OWNER, Role.ADMIN, Role.ANALYST, Role.VIEWER)}
    assert isinstance(world.members[Principal.OWNER], Member)
