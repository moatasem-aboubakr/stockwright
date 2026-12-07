"""PostgreSQL helpers shared by the test suites: create a throwaway database bootstrapped like production.

Kept out of ``conftest.py`` so that test modules can import them by a unique module name; several directories
have their own ``conftest.py`` and ``from conftest import ...`` resolves to whichever was loaded last.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

import psycopg
from psycopg import sql
from sqlalchemy.engine import make_url

from stockwright.app.migrate import upgrade

REPO_ROOT = Path(__file__).resolve().parents[1]
INIT_SQL = REPO_ROOT / "deploy" / "postgres" / "init.sql"
DEFAULT_ADMIN_URL = "postgresql://postgres:devpostgres@127.0.0.1:54329/postgres"
OWNER_PASSWORD = "owner-test-password"
API_PASSWORD = "api-test-password"
# Roles are cluster-wide; concurrent test sessions serialise their (idempotent) bootstrap on this lock.
BOOTSTRAP_LOCK_ID = 7_202_612


@dataclass(frozen=True)
class TestDatabase:
    name: str
    admin_url: str  # superuser, connected to the test database
    owner_url: str  # stockwright_owner (psycopg URL)
    app_url: str  # stockwright_api (psycopg URL)

    @property
    def app_sqlalchemy_url(self) -> str:
        return self.app_url.replace("postgresql://", "postgresql+psycopg://", 1)


def _with_credentials(base: str, user: str, password: str, database: str) -> str:
    url = make_url(base).set(username=user, password=password, database=database)
    return url.render_as_string(hide_password=False)


def bootstrap_database(admin_url: str, name: str) -> TestDatabase:
    database_admin_url = make_url(admin_url).set(database=name).render_as_string(hide_password=False)
    with psycopg.connect(admin_url, autocommit=True) as admin:
        admin.execute(sql.SQL("CREATE DATABASE {}").format(sql.Identifier(name)))
        admin.execute("SELECT pg_advisory_lock(%s)", (BOOTSTRAP_LOCK_ID,))
        try:
            with psycopg.connect(database_admin_url, autocommit=True) as conn:
                conn.execute("SELECT set_config('stockwright.owner_password', %s, false)", (OWNER_PASSWORD,))
                conn.execute("SELECT set_config('stockwright.api_password', %s, false)", (API_PASSWORD,))
                conn.execute(INIT_SQL.read_text())
        finally:
            admin.execute("SELECT pg_advisory_unlock(%s)", (BOOTSTRAP_LOCK_ID,))
    owner_url = _with_credentials(admin_url, "stockwright_owner", OWNER_PASSWORD, name)
    upgrade(owner_url.replace("postgresql://", "postgresql+psycopg://", 1))
    return TestDatabase(
        name=name,
        admin_url=database_admin_url,
        owner_url=owner_url,
        app_url=_with_credentials(admin_url, "stockwright_api", API_PASSWORD, name),
    )


def drop_database(admin_url: str, name: str) -> None:
    with psycopg.connect(admin_url, autocommit=True) as admin:
        admin.execute(sql.SQL("DROP DATABASE IF EXISTS {} WITH (FORCE)").format(sql.Identifier(name)))
