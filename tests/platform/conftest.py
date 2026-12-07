"""Fixtures for API-level platform tests."""

from __future__ import annotations

import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import TYPE_CHECKING

import psycopg
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from platform_support import CLIENT_IP, ORIGIN, PASSWORD, Account, Browser, unique_email
from pydantic import SecretStr

import stockwright.app.worker.handlers  # noqa: F401 - registers the platform job handlers
from stockwright.app.config import Settings
from stockwright.app.context import Platform
from stockwright.app.db import utcnow
from stockwright.app.main import create_app
from stockwright.app.models import Membership, Role, User

if TYPE_CHECKING:
    from db_support import TestDatabase


@pytest.fixture(scope="session")
def state_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    return tmp_path_factory.mktemp("stockwright")


@pytest.fixture(scope="session")
def settings(database: TestDatabase, encryption_key: str, state_dir: Path) -> Settings:
    return Settings(
        environment="test",
        database_url=SecretStr(database.app_sqlalchemy_url),
        app_origin=ORIGIN,
        cookie_secure=False,
        email_backend="file",
        email_outbox_dir=state_dir / "outbox",
        artifact_dir=state_dir / "artifacts",
        secret_encryption_key=SecretStr(encryption_key),
        # Cheap argon2 parameters keep the suite fast; production refuses anything below RFC 9106.
        password_hash_time_cost=1,
        password_hash_memory_kib=1024,
        password_hash_parallelism=1,
        metrics_token=SecretStr("metrics-test-token"),
        log_json=False,
        log_level="WARNING",
        database_pool_size=5,
    )


@pytest.fixture(scope="session")
def platform(settings: Settings) -> Iterator[Platform]:
    shared = Platform.build(settings)
    yield shared
    shared.database.dispose()


@pytest.fixture(scope="session")
def app(platform: Platform) -> FastAPI:
    return create_app(platform=platform)


@pytest.fixture
def owner_conn(database: TestDatabase) -> Iterator[psycopg.Connection]:
    """A connection as the schema owner, for arranging state and inspecting results."""
    with psycopg.connect(database.owner_url, autocommit=True) as conn:
        yield conn


@pytest.fixture(autouse=True)
def _isolated_queue_and_buckets(request: pytest.FixtureRequest) -> None:
    """Rate-limit buckets and pending jobs never leak between tests."""
    if "database" not in request.fixturenames and "app" not in request.fixturenames:
        return
    database: TestDatabase = request.getfixturevalue("database")
    with psycopg.connect(database.owner_url, autocommit=True) as conn:
        conn.execute("TRUNCATE rate_limits")
        conn.execute("DELETE FROM jobs WHERE status IN ('queued', 'running')")


@pytest.fixture
def browser(app: FastAPI) -> Iterator[Browser]:
    with TestClient(app, base_url=ORIGIN, client=(CLIENT_IP, 50000)) as client:
        yield Browser(client)


@pytest.fixture
def new_browser(app: FastAPI) -> Iterator[Callable[[], Browser]]:
    clients: list[TestClient] = []

    def make() -> Browser:
        client = TestClient(app, base_url=ORIGIN, client=(CLIENT_IP, 50000))
        clients.append(client)
        return Browser(client)

    yield make
    for client in clients:
        client.close()


@pytest.fixture
def make_account(platform: Platform, new_browser: Callable[[], Browser]) -> Callable[..., Account]:
    """Create a verified user directly in the database and sign them in through the API."""

    def make(label: str = "user", *, verified: bool = True) -> Account:
        address = unique_email(label)
        with platform.database.transaction() as db:
            user = User(
                email=address,
                password_hash=platform.passwords.hash(PASSWORD),
                display_name=label.capitalize(),
                email_verified_at=utcnow() if verified else None,
            )
            db.add(user)
            db.flush()
            user_id = user.id
        browser = new_browser()
        if verified:
            response = browser.login(address)
            assert response.status_code == 200, response.text
        browser.user_id = user_id
        return Account(user_id=user_id, email=address, browser=browser)

    return make


@pytest.fixture
def make_org(platform: Platform) -> Callable[..., uuid.UUID]:
    """Create an organisation through the API as ``owner`` and add other accounts with the given roles."""

    def make(
        owner: Account, members: dict[Role, list[Account]] | None = None, name: str = "Acme"
    ) -> uuid.UUID:
        response = owner.browser.post("/api/v1/orgs", {"name": name})
        assert response.status_code == 201, response.text
        org_id = uuid.UUID(response.json()["id"])
        with platform.database.transaction() as db:
            for role, accounts in (members or {}).items():
                for account in accounts:
                    db.add(Membership(org_id=org_id, user_id=account.user_id, role=role.value))
        return org_id

    return make
