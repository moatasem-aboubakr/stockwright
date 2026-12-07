"""Information disclosure and mass assignment (SECURITY_TESTING.md DISC-*, AUTHZ-04)."""

from __future__ import annotations

import uuid
from collections.abc import Callable
from typing import TYPE_CHECKING

import psycopg
import pytest
from platform_support import PASSWORD, Account, Browser, unique_email
from pydantic import ValidationError
from sqlalchemy import create_engine, text
from sqlalchemy.exc import DBAPIError

from stockwright.app.config import Settings
from stockwright.app.worker.executors import _describe

if TYPE_CHECKING:
    from db_support import TestDatabase


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("database_url", "mysql://stockwright_api:Sup3r-Secret-Pa55@db/stockwright"),
        ("secret_encryption_key", "Sup3r-Secret-Pa55-not-base64!"),
        ("secret_encryption_key", "U3VwM3ItU2VjcmV0LVBhNTU="),  # gitleaks:allow - synthetic key
        ("migration_database_url", "sqlite:///Sup3r-Secret-Pa55"),
    ],
)
def test_configuration_errors_do_not_echo_secret_values(field: str, value: str) -> None:
    """Regression SEC-04: pydantic printed the rejected value (``input_value=...``) in start-up errors."""
    with pytest.raises(ValidationError) as rejected:
        Settings(**{field: value})  # as from the environment: plain strings
    message = str(rejected.value)
    assert "Sup3r-Secret-Pa55" not in message, message
    assert "U3VwM3ItU2VjcmV0" not in message, message


def test_job_errors_shown_to_members_carry_no_sql(database: TestDatabase) -> None:
    """Regression SEC-05: a database error's text (stored in jobs.error, readable by every member through
    GET /jobs/{id}) included the SQL statement."""
    engine = create_engine(database.app_sqlalchemy_url, hide_parameters=True)
    try:
        with engine.connect() as conn:
            conn.execute(
                text("INSERT INTO products (org_id, sku) VALUES (:org, :sku)"),
                {"org": uuid.uuid4(), "sku": "a\x00b"},
            )
    except DBAPIError as exc:
        described = _describe(exc)
    else:  # pragma: no cover - the statement must fail
        raise AssertionError("NUL text was accepted")
    finally:
        engine.dispose()
    assert described.startswith("DataError: ")
    for fragment in ("INSERT", "[SQL", "sqlalche.me"):
        assert fragment not in described, described
    assert _describe(ValueError("plain")) == "ValueError: plain"


def test_job_errors_keep_only_the_servers_primary_message(database: TestDatabase) -> None:
    """Regression SEC-05 (review): the driver's own text adds ``LINE n:`` excerpts of the statement and
    ``CONTEXT`` lines with parameter values; only the primary message may reach jobs.error."""
    engine = create_engine(database.app_sqlalchemy_url, hide_parameters=True)
    described: list[str] = []
    try:
        for statement, parameters in (
            ("SELECT nosuch_column FROM products WHERE sku = 'internal-marker'", {}),
            ("SELECT CAST(:value AS uuid)", {"value": "internal-marker"}),
        ):
            with engine.connect() as conn:
                try:
                    conn.execute(text(statement), parameters)
                except DBAPIError as exc:
                    described.append(_describe(exc))
    finally:
        engine.dispose()
    assert len(described) == 2, described
    assert described[0].startswith("ProgrammingError: UndefinedColumn: "), described
    assert described[1].startswith("DataError: InvalidTextRepresentation: "), described
    for text_ in described:
        for fragment in ("\n", "LINE", "FROM products", "CONTEXT", "$1"):
            assert fragment not in text_, text_


def test_extra_fields_cannot_set_protected_attributes(
    make_account: Callable[..., Account],
    make_org: Callable[..., uuid.UUID],
    new_browser: Callable[[], Browser],
    owner_conn: psycopg.Connection,
) -> None:
    owner, member = make_account("mass"), make_account("massmember")
    org_id = make_org(owner)
    owner_conn.execute("UPDATE organizations SET plan = 'team' WHERE id = %s", (org_id,))
    other_org = make_org(make_account("massother"), name="Other")
    created = owner.browser.post(
        "/api/v1/orgs", {"name": "Mass", "plan": "business", "id": str(other_org), "slug": "x"}
    )
    assert created.status_code == 201
    new_org = created.json()["id"]
    renamed = owner.browser.patch(
        f"/api/v1/orgs/{new_org}", {"name": "Mass 2", "plan": "business", "slug": "y", "deleted_at": None}
    )
    assert renamed.status_code == 200
    address = unique_email("massreg")
    registered = new_browser().post(
        "/api/v1/auth/register",
        {
            "email": address,
            "password": PASSWORD,
            "display_name": "m",
            "email_verified_at": "2020-01-01T00:00:00Z",
            "is_platform_admin": True,
        },
    )
    assert registered.status_code == 202
    key = owner.browser.post(
        f"/api/v1/orgs/{org_id}/api-keys", {"name": "k", "scopes": ["read"], "org_id": str(other_org)}
    )
    assert key.status_code == 201
    with owner_conn.transaction():
        owner_conn.execute(
            "INSERT INTO memberships (org_id, user_id, role) VALUES (%s, %s, 'viewer')",
            (org_id, member.user_id),
        )
    role = owner.browser.patch(
        f"/api/v1/orgs/{org_id}/members/{member.user_id}", {"role": "analyst", "org_id": str(other_org)}
    )
    assert role.status_code == 200
    strict = {
        "supply": owner.browser.client.put(
            f"/api/v1/orgs/{org_id}/settings/supply",
            json={
                "review_period_weeks": 1,
                "service_level": 0.9,
                "holding_cost_rate": 0.2,
                "default_lead_time_mean_weeks": 2,
                "default_lead_time_cv": 0.3,
                "budget_cap": None,
                "currency": "EUR",
                "rule_cover_weeks": 4,
                "rule_lookback_weeks": 8,
                "org_id": str(other_org),
            },
            headers=owner.browser._headers(None),
        ).status_code,
        "product": owner.browser.patch(
            f"/api/v1/orgs/{org_id}/products/ANY", {"description": "x", "sku": "B", "org_id": str(other_org)}
        ).status_code,
    }
    assert strict == {"supply": 422, "product": 422}
    assert owner_conn.execute(
        "SELECT plan, slug LIKE 'mass%%', name FROM organizations WHERE id = %s", (new_org,)
    ).fetchone() == (
        "free",
        True,
        "Mass 2",
    )
    assert owner_conn.execute(
        "SELECT email_verified_at, is_platform_admin FROM users WHERE email = %s", (address,)
    ).fetchone() == (
        None,
        False,
    )
    assert owner_conn.execute(
        "SELECT org_id FROM api_keys WHERE id = %s", (key.json()["id"],)
    ).fetchone() == (org_id,)
    assert owner_conn.execute(
        "SELECT org_id, role FROM memberships WHERE user_id = %s", (member.user_id,)
    ).fetchall() == [(org_id, "analyst")]
