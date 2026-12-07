"""Authorisation on every product endpoint: the §5.1 role matrix, API-key scopes, and cross-tenant isolation
(another organisation's resources are indistinguishable from missing ones, by path and by id)."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta

import httpx
import psycopg
import pytest
from platform_support import Account, Browser, error_code, run_jobs
from product_support import (
    PANEL_START,
    PANEL_WEEKS,
    bearer,
    create_key,
    inventory_csv,
    load_panel,
    promote,
    run_backtest,
    trend_panel,
    upload,
    upload_and_ingest,
)

from stockwright.app.context import Platform
from stockwright.app.models import Membership, Role

SUPPLY = {
    "review_period_weeks": 1,
    "service_level": 0.95,
    "holding_cost_rate": 0.2,
    "default_lead_time_mean_weeks": 2.0,
    "default_lead_time_cv": 0.3,
    "budget_cap": None,
    "currency": "GBP",
    "rule_cover_weeks": 4,
    "rule_lookback_weeks": 8,
}


@dataclass
class Ready:
    """An organisation with one of every product resource."""

    org_id: uuid.UUID
    owner: Account
    upload_id: str
    backtest_id: str
    model_id: str
    run_id: str
    proposal_id: str
    approved_id: str
    sku: str


def _ready(platform: Platform, owner: Account, org_id: uuid.UUID, prefix: str) -> Ready:
    panel = trend_panel(n_skus=4)
    panel["sku"] = panel["sku"].str.replace("SKU", prefix)
    loaded = load_panel(platform, owner, org_id, panel)
    backtest = run_backtest(platform, owner, org_id, ["naive"])
    model_id = backtest["summary"]["candidate_model_version_id"]
    assert promote(owner, org_id, model_id).json()["decision"]["outcome"] == "promote"
    owner.browser.post(f"/api/v1/orgs/{org_id}/forecasts")
    run_jobs(platform)
    run_id = owner.browser.get(f"/api/v1/orgs/{org_id}/forecasts/latest").json()["run"]["id"]
    skus = sorted(panel["sku"].unique())
    origin = PANEL_START + timedelta(weeks=PANEL_WEEKS - 1)
    upload_and_ingest(platform, owner.browser, org_id, "inventory", inventory_csv(skus, origin, 3))
    proposal = owner.browser.post(f"/api/v1/orgs/{org_id}/order-proposals").json()["id"]
    approved = owner.browser.post(f"/api/v1/orgs/{org_id}/order-proposals").json()["id"]
    assert owner.browser.post(f"/api/v1/orgs/{org_id}/order-proposals/{approved}/approve").status_code == 200
    return Ready(org_id, owner, loaded["id"], backtest["id"], model_id, run_id, proposal, approved, skus[0])


@pytest.fixture
def ready_pair(
    platform: Platform, make_account: Callable[..., Account], make_org: Callable[..., uuid.UUID]
) -> tuple[Ready, Ready]:
    alice, bob = make_account("alice"), make_account("bob")
    org_a, org_b = make_org(alice, name="Alpha"), make_org(bob, name="Beta")
    return _ready(platform, alice, org_a, "ASKU"), _ready(platform, bob, org_b, "BSKU")


def _read_paths(r: Ready, org: uuid.UUID | None = None) -> list[str]:
    o = org or r.org_id
    return [
        f"/api/v1/orgs/{o}/uploads",
        f"/api/v1/orgs/{o}/uploads/{r.upload_id}",
        f"/api/v1/orgs/{o}/uploads/{r.upload_id}/quarantine",
        f"/api/v1/orgs/{o}/catalog",
        f"/api/v1/orgs/{o}/catalog/{r.sku}",
        f"/api/v1/orgs/{o}/settings/supply",
        f"/api/v1/orgs/{o}/backtests",
        f"/api/v1/orgs/{o}/backtests/{r.backtest_id}",
        f"/api/v1/orgs/{o}/backtests/{r.backtest_id}/skus/{r.sku}",
        f"/api/v1/orgs/{o}/models",
        f"/api/v1/orgs/{o}/gate-decisions",
        f"/api/v1/orgs/{o}/forecasts/latest",
        f"/api/v1/orgs/{o}/forecasts/{r.run_id}/skus/{r.sku}",
        f"/api/v1/orgs/{o}/order-proposals",
        f"/api/v1/orgs/{o}/order-proposals/{r.proposal_id}",
        f"/api/v1/orgs/{o}/order-proposals/{r.approved_id}/export.csv",
        f"/api/v1/orgs/{o}/monitoring",
    ]


def _call(browser: Browser, method: str, path: str, body: object = None) -> httpx.Response:
    if method == "GET":
        return browser.get(path)
    if method == "UPLOAD":
        return upload(browser, uuid.UUID(path.split("/")[4]), "orders", b"order_id\n1\n", "x.csv")
    return browser.client.request(method, path, json=body, headers=browser._headers(None))


def _write_calls(r: Ready, org: uuid.UUID | None = None) -> list[tuple[str, str, object, Role]]:
    o = org or r.org_id
    return [
        ("UPLOAD", f"/api/v1/orgs/{o}/uploads", None, Role.ANALYST),
        ("PATCH", f"/api/v1/orgs/{o}/products/{r.sku}", {"moq": 2}, Role.ANALYST),
        ("POST", f"/api/v1/orgs/{o}/backtests", {"families": ["naive"]}, Role.ANALYST),
        ("POST", f"/api/v1/orgs/{o}/forecasts", None, Role.ANALYST),
        ("POST", f"/api/v1/orgs/{o}/order-proposals", None, Role.ANALYST),
        ("POST", f"/api/v1/orgs/{o}/cycles", None, Role.ANALYST),
        ("PUT", f"/api/v1/orgs/{o}/settings/supply", SUPPLY, Role.ADMIN),
        ("POST", f"/api/v1/orgs/{o}/models/{r.model_id}/promote", None, Role.ADMIN),
        ("POST", f"/api/v1/orgs/{o}/models/{r.model_id}/rollback", None, Role.ADMIN),
        ("POST", f"/api/v1/orgs/{o}/order-proposals/{r.proposal_id}/approve", None, Role.ADMIN),
        ("POST", f"/api/v1/orgs/{o}/order-proposals/{r.proposal_id}/reject", None, Role.ADMIN),
    ]


def test_role_matrix_on_product_endpoints(
    platform: Platform, make_account: Callable[..., Account], ready_pair: tuple[Ready, Ready]
) -> None:
    ready = ready_pair[1]
    members = {role: make_account(role.value) for role in (Role.ADMIN, Role.ANALYST, Role.VIEWER)}
    with platform.database.transaction() as db:
        for role, account in members.items():
            db.add(Membership(org_id=ready.org_id, user_id=account.user_id, role=role.value))
    for path in _read_paths(ready):
        for role, account in members.items():
            response = account.browser.get(path)
            assert response.status_code == 200, (role, path, response.text)
    for method, path, body, minimum in _write_calls(ready):
        for role, account in members.items():
            response = _call(account.browser, method, path, body)
            if role.at_least(minimum):
                assert response.status_code not in (401, 403, 404), (role, path, response.text)
            else:
                assert response.status_code == 403, (role, path, response.text)
                assert error_code(response) == "forbidden"


def test_api_key_scopes_on_product_endpoints(
    platform: Platform,
    new_browser: Callable[[], Browser],
    owner_conn: psycopg.Connection,
    ready_pair: tuple[Ready, Ready],
) -> None:
    mine, theirs = ready_pair
    owner_conn.execute("UPDATE organizations SET plan = 'team' WHERE id = %s", (mine.org_id,))
    read_key = create_key(mine.owner, mine.org_id, ["read"])
    ingest_key = create_key(mine.owner, mine.org_id, ["ingest:write"])
    script = new_browser().client
    for path in _read_paths(mine):
        assert script.get(path, headers=bearer(read_key)).status_code == 200, path
        assert error_code(script.get(path, headers=bearer(ingest_key))) == "insufficient_scope", path
    for path in _read_paths(theirs):
        assert error_code(script.get(path, headers=bearer(read_key))) == "org_not_found", path
    for method, path, body, _ in _write_calls(mine):
        if method == "UPLOAD":
            response = script.post(
                path,
                files={"file": ("x.csv", b"a\n1\n", "text/csv")},
                data={"kind": "orders"},
                headers=bearer(read_key),
            )
        else:
            response = script.request(method, path, json=body, headers=bearer(read_key))
        assert error_code(response) == "session_required", (method, path)
    exported = script.get(_read_paths(mine)[-2], headers=bearer(read_key))
    assert exported.headers["content-type"].startswith("text/csv")
    actor = owner_conn.execute(
        "SELECT actor_api_key_id IS NOT NULL FROM audit_log WHERE org_id = %s AND action = "
        "'order_proposal.exported' ORDER BY id DESC LIMIT 1",
        (mine.org_id,),
    ).fetchone()
    assert actor == (True,)


def test_cross_tenant_isolation(
    platform: Platform, owner_conn: psycopg.Connection, ready_pair: tuple[Ready, Ready]
) -> None:
    mine, theirs = ready_pair
    alice = mine.owner.browser
    # Another organisation's paths do not exist for a non-member, whatever the method.
    for path in _read_paths(theirs):
        assert error_code(alice.get(path)) == "org_not_found", path
    for method, path, body, _ in _write_calls(theirs):
        assert error_code(_call(alice, method, path, body)) == "org_not_found", path

    # Their ids under my organisation are simply not found, and nothing of theirs changes.
    a = f"/api/v1/orgs/{mine.org_id}"
    expectations = {
        f"{a}/uploads/{theirs.upload_id}": "upload_not_found",
        f"{a}/uploads/{theirs.upload_id}/quarantine": "upload_not_found",
        f"{a}/catalog/{theirs.sku}": "sku_not_found",
        f"{a}/backtests/{theirs.backtest_id}": "backtest_not_found",
        f"{a}/backtests/{theirs.backtest_id}/skus/{theirs.sku}": "backtest_not_found",
        f"{a}/forecasts/{theirs.run_id}/skus/{theirs.sku}": "forecast_run_not_found",
        f"{a}/order-proposals/{theirs.proposal_id}": "order_proposal_not_found",
        f"{a}/order-proposals/{theirs.approved_id}/export.csv": "order_proposal_not_found",
    }
    for path, code in expectations.items():
        assert error_code(alice.get(path)) == code, path
    writes = {
        ("PATCH", f"{a}/products/{theirs.sku}", '{"moq": 99}'): "sku_not_found",
        ("POST", f"{a}/models/{theirs.model_id}/promote", None): "model_not_found",
        ("POST", f"{a}/models/{theirs.model_id}/rollback", None): "model_not_found",
        ("POST", f"{a}/order-proposals/{theirs.proposal_id}/approve", None): "order_proposal_not_found",
        ("POST", f"{a}/order-proposals/{theirs.proposal_id}/reject", None): "order_proposal_not_found",
    }
    for (method, path, body), code in writes.items():
        response = alice.client.request(
            method, path, content=body, headers={**alice._headers(None), "Content-Type": "application/json"}
        )
        assert error_code(response) == code, path
    foreign_run = alice.post(f"{a}/order-proposals", {"forecast_run_id": theirs.run_id})
    assert error_code(foreign_run) == "forecast_run_not_found"
    listed = alice.get(f"{a}/catalog", params={"limit": 200}).json()
    assert {i["sku"] for i in listed["items"]} == {f"ASKU{k:02d}" for k in range(4)}
    assert all(m["id"] != theirs.model_id for m in alice.get(f"{a}/models").json()["items"])

    bob = theirs.owner.browser
    b = f"/api/v1/orgs/{theirs.org_id}"
    assert bob.get(f"{b}/order-proposals/{theirs.proposal_id}").json()["status"] == "draft"
    assert bob.get(f"{b}/catalog/{theirs.sku}").json()["moq"] == 1
    assert next(m for m in bob.get(f"{b}/models").json()["items"] if m["id"] == theirs.model_id)["stage"] == (
        "champion"
    )

    # Row-level security: a transaction bound to one tenant sees none of the other's product rows.
    owner_conn.execute("SELECT set_config('app.org_id', %s, false)", (str(mine.org_id),))
    for table in (
        "forecast_values",
        "order_lines_proposed",
        "model_versions",
        "monitor_points",
        "demand_weekly",
    ):
        count = owner_conn.execute(
            f"SELECT count(*) FROM {table} WHERE org_id = %s",  # noqa: S608 - literal table names
            (theirs.org_id,),
        ).fetchone()
        assert count == (0,), table
    leaked = owner_conn.execute("SELECT count(*) FROM demand_weekly WHERE sku LIKE 'BSKU%%'").fetchone()
    assert leaked == (0,)
