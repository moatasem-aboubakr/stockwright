"""Cross-tenant object references on every route with an id (SECURITY_TESTING.md AUTHZ-03).

Two organisations each hold one of every resource (upload, backtest, model, forecast run, proposal, job,
export, API key, invitation, member, session). For every mounted route with an id in its path, the owner of
one organisation calls their own organisation's path with the other organisation's ids, in both directions.
Each call must answer 404 ``<thing>_not_found``, exactly like an id that does not exist, and change nothing.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable
from dataclasses import dataclass
from datetime import timedelta

import psycopg
import pytest
from platform_support import Account, run_jobs
from product_support import (
    PANEL_START,
    PANEL_WEEKS,
    inventory_csv,
    load_panel,
    promote,
    run_backtest,
    trend_panel,
    upload_and_ingest,
)
from security_support import API, error_code_or_none, fill, mounted_routes, path_params, send

from stockwright.app.context import Platform
from stockwright.app.models import Membership

ID_ROUTES = [r for r in mounted_routes() if set(path_params(r[1])) - {"org_id"}]
BODIES = {
    ("PATCH", "/orgs/{org_id}/products/{sku:path}"): {"moq": 99},
    ("PATCH", "/orgs/{org_id}/members/{user_id}"): {"role": "viewer"},
}


@dataclass
class Tenant:
    owner: Account
    ids: dict[str, str]


def _tenant(
    platform: Platform, make_account: Callable[..., Account], make_org: Callable[..., uuid.UUID], prefix: str
) -> Tenant:
    owner, admin = make_account(f"{prefix}owner"), make_account(f"{prefix}admin")
    org_id = make_org(owner, name=f"Tenant {prefix}")
    with platform.database.transaction() as db:
        db.add(Membership(org_id=org_id, user_id=admin.user_id, role="admin"))
    # Room for the invitation and the API key; the operator grants a plan as a verified webhook would.
    with platform.database.engine.begin() as conn:
        conn.exec_driver_sql("UPDATE organizations SET plan = 'team' WHERE id = %s", (str(org_id),))
    browser = owner.browser
    panel = trend_panel(n_skus=3)
    panel["sku"] = panel["sku"].str.replace("SKU", f"{prefix}-SKU")
    loaded = load_panel(platform, owner, org_id, panel)
    backtest = run_backtest(platform, owner, org_id, ["naive"])
    model_id = backtest["summary"]["candidate_model_version_id"]
    assert promote(owner, org_id, model_id).json()["decision"]["outcome"] == "promote"
    browser.post(f"{API}/orgs/{org_id}/forecasts")
    run_jobs(platform)
    run_id = browser.get(f"{API}/orgs/{org_id}/forecasts/latest").json()["run"]["id"]
    skus = sorted(panel["sku"].unique())
    origin = PANEL_START + timedelta(weeks=PANEL_WEEKS - 1)
    upload_and_ingest(platform, browser, org_id, "inventory", inventory_csv(skus, origin, 3))
    proposal_id = browser.post(f"{API}/orgs/{org_id}/order-proposals").json()["id"]
    export_job = browser.post(f"{API}/orgs/{org_id}/export").json()["id"]
    run_jobs(platform)
    key_id = browser.post(f"{API}/orgs/{org_id}/api-keys", {"name": "k", "scopes": ["read"]}).json()["id"]
    invitation_id = browser.post(
        f"{API}/orgs/{org_id}/invitations", {"email": f"invitee-{prefix}@example.com", "role": "viewer"}
    ).json()["id"]
    session_id = next(s["id"] for s in browser.get(f"{API}/auth/sessions").json() if s["current"])
    return Tenant(
        owner=owner,
        ids={
            "org_id": str(org_id),
            "upload_id": loaded["id"],
            "backtest_id": backtest["id"],
            "model_id": model_id,
            "run_id": run_id,
            "proposal_id": proposal_id,
            "job_id": export_job,
            "key_id": key_id,
            "invitation_id": invitation_id,
            "user_id": str(admin.user_id),
            "session_id": session_id,
            "sku": skus[0],
        },
    )


@pytest.fixture
def tenants(
    platform: Platform, make_account: Callable[..., Account], make_org: Callable[..., uuid.UUID]
) -> tuple[Tenant, Tenant]:
    return _tenant(platform, make_account, make_org, "a"), _tenant(platform, make_account, make_org, "b")


def _snapshot(conn: psycopg.Connection, tenant: Tenant) -> tuple[object, ...]:
    ids = tenant.ids
    conn.execute("SELECT set_config('app.org_id', %s, false)", (ids["org_id"],))
    return (
        conn.execute("SELECT status FROM order_proposals WHERE id = %s", (ids["proposal_id"],)).fetchone(),
        conn.execute("SELECT stage FROM model_versions WHERE id = %s", (ids["model_id"],)).fetchone(),
        conn.execute(
            "SELECT moq FROM products WHERE org_id = %s AND sku = %s", (ids["org_id"], ids["sku"])
        ).fetchone(),
        conn.execute("SELECT revoked_at FROM api_keys WHERE id = %s", (ids["key_id"],)).fetchone(),
        conn.execute("SELECT used_at FROM one_time_tokens WHERE id = %s", (ids["invitation_id"],)).fetchone(),
        conn.execute(
            "SELECT role FROM memberships WHERE org_id = %s AND user_id = %s", (ids["org_id"], ids["user_id"])
        ).fetchone(),
        conn.execute("SELECT revoked_at FROM sessions WHERE id = %s", (ids["session_id"],)).fetchone(),
        conn.execute("SELECT count(*) FROM uploads WHERE org_id = %s", (ids["org_id"],)).fetchone(),
    )


def test_every_id_route_hides_the_other_tenants_objects(
    tenants: tuple[Tenant, Tenant], owner_conn: psycopg.Connection
) -> None:
    assert len(ID_ROUTES) >= 21, ID_ROUTES  # 21 routes carry an id besides org_id at the time of writing
    first, second = tenants
    before = (_snapshot(owner_conn, first), _snapshot(owner_conn, second))
    failures = []
    for attacker, victim in ((first, second), (second, first)):
        for method, template in ID_ROUTES:
            # The attacker's own organisation in the path, every other id taken from the victim.
            values = victim.ids | {"org_id": attacker.ids["org_id"]}
            path = fill(template, values)
            response = send(attacker.owner.browser, method, path, BODIES.get((method, template)))
            code = error_code_or_none(response)
            # The same call with fresh random ids: the answer must be indistinguishable.
            missing = {k: str(uuid.uuid4()) for k in victim.ids} | {
                "org_id": attacker.ids["org_id"],
                "sku": "NO-SUCH-SKU",
            }
            control = send(
                attacker.owner.browser, method, fill(template, missing), BODIES.get((method, template))
            )
            ok = (
                response.status_code == 404
                and code is not None
                and code.endswith("_not_found")
                and code != "org_not_found"
                and (control.status_code, error_code_or_none(control)) == (404, code)
            )
            if not ok:
                failures.append((method, template, response.status_code, code, control.status_code))
    assert failures == []
    after = (_snapshot(owner_conn, first), _snapshot(owner_conn, second))
    assert after == before


def test_another_tenants_forecast_run_cannot_seed_a_proposal(tenants: tuple[Tenant, Tenant]) -> None:
    first, second = tenants
    response = first.owner.browser.post(
        f"{API}/orgs/{first.ids['org_id']}/order-proposals", {"forecast_run_id": second.ids["run_id"]}
    )
    assert error_code_or_none(response) == "forecast_run_not_found"
