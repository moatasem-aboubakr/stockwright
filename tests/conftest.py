"""Shared fixtures: a throwaway PostgreSQL database per test session, bootstrapped exactly like production.

1. As a superuser, create ``sw_test_<random>`` and run ``deploy/postgres/init.sql`` in it (roles and grants).
2. As ``stockwright_owner``, apply the Alembic migrations.
3. The application connects as ``stockwright_api`` (member of ``stockwright_app``, no BYPASSRLS).

Set ``STOCKWRIGHT_TEST_DATABASE_URL`` to a superuser URL to use another server; tests needing the database are
skipped when it is unreachable.
"""

from __future__ import annotations

import base64
import os
import uuid
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path

import psycopg
import pytest
from psycopg import sql
from sqlalchemy.engine import make_url

from stockwright.app.migrate import upgrade

REPO_ROOT = Path(__file__).resolve().parents[1]
INIT_SQL = REPO_ROOT / "deploy" / "postgres" / "init.sql"
DEFAULT_ADMIN_URL = "postgresql://postgres:devpostgres@127.0.0.1:54329/postgres"
OWNER_PASSWORD = "owner-test-password"
API_PASSWORD = "api-test-password"
# Roles are cluster-wide; concurrent test sessions serialise their (idempotent) bootstrap on this lock.
_BOOTSTRAP_LOCK_ID = 7_202_612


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
        admin.execute("SELECT pg_advisory_lock(%s)", (_BOOTSTRAP_LOCK_ID,))
        try:
            with psycopg.connect(database_admin_url, autocommit=True) as conn:
                conn.execute("SELECT set_config('stockwright.owner_password', %s, false)", (OWNER_PASSWORD,))
                conn.execute("SELECT set_config('stockwright.api_password', %s, false)", (API_PASSWORD,))
                conn.execute(INIT_SQL.read_text())
        finally:
            admin.execute("SELECT pg_advisory_unlock(%s)", (_BOOTSTRAP_LOCK_ID,))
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


@pytest.fixture(scope="session")
def admin_url() -> str:
    url = os.environ.get("STOCKWRIGHT_TEST_DATABASE_URL", DEFAULT_ADMIN_URL)
    try:
        with psycopg.connect(url, connect_timeout=3):
            pass
    except psycopg.OperationalError as exc:
        pytest.skip(f"PostgreSQL is not reachable at the test URL: {exc}")
    return url


@pytest.fixture(scope="session")
def database(admin_url: str) -> Iterator[TestDatabase]:
    name = f"sw_test_{uuid.uuid4().hex[:12]}"
    try:
        yield bootstrap_database(admin_url, name)
    finally:
        drop_database(admin_url, name)


@pytest.fixture
def scratch_database(admin_url: str) -> Iterator[TestDatabase]:
    """An additional, fully bootstrapped database for tests that alter the schema itself."""
    name = f"sw_scratch_{uuid.uuid4().hex[:12]}"
    try:
        yield bootstrap_database(admin_url, name)
    finally:
        drop_database(admin_url, name)


@pytest.fixture(scope="session")
def encryption_key() -> str:
    return base64.b64encode(os.urandom(32)).decode()
