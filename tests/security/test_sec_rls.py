"""The application database role cannot reach across tenants or switch off row-level security
(SECURITY_TESTING.md RLS-*). Raw SQL as ``stockwright_api``, the role the API and worker log in as."""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from typing import TYPE_CHECKING

import psycopg
import pytest

from stockwright.app.models import TENANT_TABLE_NAMES

if TYPE_CHECKING:
    from db_support import TestDatabase


@pytest.fixture
def tenants(database: TestDatabase) -> Iterator[tuple[uuid.UUID, uuid.UUID]]:
    org_a, org_b = uuid.uuid4(), uuid.uuid4()
    with psycopg.connect(database.owner_url, autocommit=True) as conn:
        for org in (org_a, org_b):
            conn.execute(
                "INSERT INTO organizations (id, name, slug) VALUES (%s, 'RLS', %s)",
                (org, f"rls-{org.hex[:10]}"),
            )
            with conn.transaction():
                conn.execute("SELECT set_config('app.org_id', %s, true)", (str(org),))
                conn.execute("INSERT INTO products (org_id, sku) VALUES (%s, 'P1')", (org,))
    yield org_a, org_b
    with psycopg.connect(database.owner_url, autocommit=True) as conn:
        conn.execute("DELETE FROM organizations WHERE id IN (%s, %s)", (org_a, org_b))


def _attempt(
    conn: psycopg.Connection, sql: str, params: tuple[object, ...] = (), bind: uuid.UUID | None = None
) -> str:
    try:
        with conn.transaction():
            if bind is not None:
                conn.execute("SELECT set_config('app.org_id', %s, true)", (str(bind),))
            cursor = conn.execute(sql, params)
            return f"ok:{cursor.rowcount}"
    except psycopg.Error as exc:
        return type(exc).__name__


def test_every_tenant_table_forces_rls_and_the_roles_cannot_bypass_it(database: TestDatabase) -> None:
    with psycopg.connect(database.admin_url) as conn:
        flags = dict(
            conn.execute(
                "SELECT c.relname, c.relrowsecurity AND c.relforcerowsecurity FROM pg_class c "
                "JOIN pg_namespace n ON n.oid = c.relnamespace WHERE n.nspname = 'public' AND c.relkind = 'r'"
            ).fetchall()
        )
        roles = conn.execute(
            "SELECT rolname, rolsuper OR rolbypassrls OR rolcreaterole OR rolcreatedb FROM pg_roles "
            "WHERE rolname IN ('stockwright_owner', 'stockwright_app', 'stockwright_api') ORDER BY rolname"
        ).fetchall()
        grant = conn.execute(
            "SELECT inherit_option, set_option FROM pg_auth_members am "
            "JOIN pg_roles r ON r.oid = am.roleid JOIN pg_roles m ON m.oid = am.member "
            "WHERE r.rolname = 'stockwright_app' AND m.rolname = 'stockwright_api'"
        ).fetchall()
    assert {t for t in TENANT_TABLE_NAMES if not flags.get(t)} == set()
    assert roles == [("stockwright_api", False), ("stockwright_app", False), ("stockwright_owner", False)]
    assert grant == [(True, False)]


def test_the_app_role_cannot_cross_tenants(
    database: TestDatabase, tenants: tuple[uuid.UUID, uuid.UUID]
) -> None:
    org_a, org_b = tenants
    with psycopg.connect(database.app_url) as conn:
        unbound = conn.execute(
            "SELECT count(*) FROM products WHERE org_id IN (%s, %s)", (org_a, org_b)
        ).fetchone()
        assert unbound == (0,)
        with conn.transaction():
            conn.execute("SELECT set_config('app.org_id', %s, true)", (str(org_a),))
            assert conn.execute("SELECT count(*) FROM products WHERE org_id = %s", (org_b,)).fetchone() == (
                0,
            )
        outcomes = {
            "insert into B while bound to A": _attempt(
                conn, "INSERT INTO products (org_id, sku) VALUES (%s, 'X')", (org_b,), org_a
            ),
            "update B while bound to A": _attempt(
                conn, "UPDATE products SET description = 'x' WHERE org_id = %s", (org_b,), org_a
            ),
            "delete B while bound to A": _attempt(
                conn, "DELETE FROM products WHERE org_id = %s", (org_b,), org_a
            ),
            "move A's row to B": _attempt(
                conn, "UPDATE products SET org_id = %s WHERE org_id = %s", (org_b, org_a), org_a
            ),
            "insert unbound": _attempt(conn, "INSERT INTO products (org_id, sku) VALUES (%s, 'Y')", (org_b,)),
        }
    assert outcomes == {
        "insert into B while bound to A": "InsufficientPrivilege",
        "update B while bound to A": "ok:0",
        "delete B while bound to A": "ok:0",
        "move A's row to B": "InsufficientPrivilege",
        "insert unbound": "InsufficientPrivilege",
    }


def test_the_app_role_cannot_switch_rls_off_or_escalate(database: TestDatabase) -> None:
    with psycopg.connect(database.app_url) as conn:
        outcomes = {
            sql: _attempt(conn, sql)
            for sql in (
                "SET ROLE stockwright_app",
                "SET ROLE stockwright_owner",
                "SET ROLE postgres",
                "SET SESSION AUTHORIZATION stockwright_owner",
                "SET LOCAL row_security = off; SELECT count(*) FROM products",
                "ALTER TABLE products NO FORCE ROW LEVEL SECURITY",
                "ALTER TABLE products DISABLE ROW LEVEL SECURITY",
                "DROP POLICY tenant_isolation ON products",
                "CREATE POLICY open_door ON products USING (true)",
                "CREATE TABLE public.attacker (x int)",
                "CREATE FUNCTION public.f() RETURNS int LANGUAGE sql AS 'SELECT 1'",
                "UPDATE audit_log SET action = 'tampered'",
                "DELETE FROM audit_log",
                "TRUNCATE audit_log",
                "SELECT pg_read_file('/etc/hosts')",
                "COPY (SELECT 1) TO PROGRAM 'true'",
                "CREATE EXTENSION IF NOT EXISTS dblink",
                "GRANT stockwright_owner TO stockwright_api",
                "ALTER ROLE stockwright_api BYPASSRLS",
            )
        }
    allowed = {sql: outcome for sql, outcome in outcomes.items() if outcome.startswith("ok")}
    assert allowed == {}


def test_binding_a_tenant_is_open_to_the_app_role_by_design(
    database: TestDatabase, tenants: tuple[uuid.UUID, uuid.UUID]
) -> None:
    """Documents the limit of RLS here (THREAT_MODEL residual risk): it stops application bugs that forget a
    tenant filter, not code running as the app role, which may set ``app.org_id`` to any organisation."""
    org_a, org_b = tenants
    with psycopg.connect(database.app_url) as conn, conn.transaction():
        conn.execute("SELECT set_config('app.org_id', %s, true)", (str(org_b),))
        assert conn.execute("SELECT count(*) FROM products WHERE org_id = %s", (org_b,)).fetchone() == (1,)
    assert org_a != org_b
