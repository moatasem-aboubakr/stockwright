"""Schema invariants: migration head, row-level security on every tenant table, role privileges."""

from __future__ import annotations

from typing import TYPE_CHECKING

import psycopg
import pytest
from alembic import command
from sqlalchemy import create_engine

from stockwright.app.db import MIGRATION_HEAD, Database
from stockwright.app.migrate import alembic_config, script_heads, upgrade
from stockwright.app.models import TENANT_TABLE_NAMES, Base

if TYPE_CHECKING:
    from db_support import TestDatabase

PLATFORM_TABLES_WITH_ORG_ID = {
    "api_keys",
    "audit_log",
    "jobs",
    "memberships",
    "one_time_tokens",
    "subscriptions",
    "usage",
}


def test_code_expects_the_migration_head() -> None:
    assert script_heads() == (MIGRATION_HEAD,)


def test_database_is_at_head(database: TestDatabase) -> None:
    with psycopg.connect(database.app_url) as conn:
        assert conn.execute("SELECT version_num FROM alembic_version").fetchone() == (MIGRATION_HEAD,)


def test_every_table_with_org_id_is_tenant_or_known_platform_table() -> None:
    with_org_id = {t.name for t in Base.metadata.sorted_tables if "org_id" in t.c}
    assert with_org_id - PLATFORM_TABLES_WITH_ORG_ID == TENANT_TABLE_NAMES


def test_row_level_security_is_enabled_forced_and_has_policy(database: TestDatabase) -> None:
    with psycopg.connect(database.owner_url) as conn:
        rows = conn.execute(
            """
            SELECT c.relname, c.relrowsecurity, c.relforcerowsecurity,
                   (SELECT count(*) FROM pg_policies p WHERE p.tablename = c.relname
                       AND p.policyname = 'tenant_isolation'
                       AND p.qual LIKE '%app.org_id%' AND p.with_check LIKE '%app.org_id%')
              FROM pg_class c JOIN pg_namespace n ON n.oid = c.relnamespace
             WHERE n.nspname = 'public' AND c.relkind = 'r'
            """
        ).fetchall()
    secured = {name for name, enabled, forced, policies in rows if enabled and forced and policies == 1}
    unsecured = {name for name, enabled, forced, _ in rows if not enabled and not forced}
    assert secured == TENANT_TABLE_NAMES
    assert TENANT_TABLE_NAMES.isdisjoint(unsecured)


def test_runtime_role_is_unprivileged(database: TestDatabase) -> None:
    with psycopg.connect(database.admin_url) as conn:
        row = conn.execute(
            """
            SELECT r.rolsuper, r.rolbypassrls, r.rolcreaterole, r.rolcreatedb, r.rolcanlogin,
                   pg_has_role('stockwright_api', 'stockwright_app', 'USAGE'),
                   (SELECT rolcanlogin FROM pg_roles WHERE rolname = 'stockwright_app'),
                   (SELECT nspowner::regrole::text FROM pg_namespace WHERE nspname = 'public')
              FROM pg_roles r WHERE r.rolname = 'stockwright_api'
            """
        ).fetchone()
    assert row == (False, False, False, False, True, True, False, "stockwright_owner")


def test_runtime_role_cannot_change_the_schema(database: TestDatabase) -> None:
    with psycopg.connect(database.app_url) as conn:
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("CREATE TABLE intruder (id int)")
        conn.rollback()
        with pytest.raises(psycopg.errors.InsufficientPrivilege):
            conn.execute("ALTER TABLE uploads DISABLE ROW LEVEL SECURITY")


def test_audit_log_is_append_only_for_the_application(database: TestDatabase) -> None:
    with psycopg.connect(database.app_url) as conn:
        conn.execute("INSERT INTO audit_log (action) VALUES ('test.append_only')")
        assert conn.execute(
            "SELECT count(*) FROM audit_log WHERE action = 'test.append_only'"
        ).fetchone() == (1,)
        conn.commit()
        for statement in (
            "UPDATE audit_log SET action = 'tampered'",
            "DELETE FROM audit_log",
            "TRUNCATE audit_log",
        ):
            with pytest.raises(psycopg.errors.InsufficientPrivilege):
                conn.execute(statement)
            conn.rollback()


def test_migrations_downgrade_to_base_and_upgrade_again(scratch_database: TestDatabase) -> None:
    url = scratch_database.owner_url.replace("postgresql://", "postgresql+psycopg://", 1)
    command.downgrade(alembic_config(url), "base")
    with psycopg.connect(scratch_database.owner_url) as conn:
        tables = conn.execute(
            "SELECT tablename FROM pg_tables WHERE schemaname = 'public' ORDER BY tablename"
        ).fetchall()
    assert tables == [("alembic_version",)]
    database = Database(create_engine(scratch_database.app_sqlalchemy_url))
    try:
        assert database.current_migration() is None  # /readyz reports migrations_pending
    finally:
        database.dispose()
    upgrade(url)
    with psycopg.connect(scratch_database.app_url) as conn:
        assert conn.execute("SELECT version_num FROM alembic_version").fetchone() == (MIGRATION_HEAD,)
        assert conn.execute("SELECT count(*) FROM uploads").fetchone() == (0,)
