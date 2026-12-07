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

import psycopg
import pytest

from db_support import (
    API_PASSWORD,
    DEFAULT_ADMIN_URL,
    OWNER_PASSWORD,
    TestDatabase,
    bootstrap_database,
    drop_database,
)

__all__ = ["API_PASSWORD", "OWNER_PASSWORD", "TestDatabase", "bootstrap_database", "drop_database"]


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
