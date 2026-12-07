"""Database engine, sessions and tenant-scoped transactions (ARCHITECTURE §4).

Tenant tables are protected by row-level security keyed on the transaction-local setting ``app.org_id``.
A session that never binds a tenant sees zero tenant rows (fail closed). ``bind_tenant`` must be called
inside an open transaction, because ``set_config(..., true)`` only lasts until that transaction ends.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterator
from contextlib import contextmanager
from datetime import UTC, datetime

from sqlalchemy import Engine, create_engine, func, select, text
from sqlalchemy.orm import Session, sessionmaker

from stockwright.app.config import Settings

# Alembic revision the code expects; /readyz reports not-ready until the database is migrated to it.
# tests/platform/test_migrations.py asserts it equals the head of migrations/versions.
MIGRATION_HEAD = "0004_order_line_bounds"


def utcnow() -> datetime:
    return datetime.now(UTC)


def create_db_engine(settings: Settings, *, pool_size: int | None = None) -> Engine:
    options = " ".join(
        (
            f"-c statement_timeout={settings.database_statement_timeout_ms}",
            f"-c lock_timeout={settings.database_lock_timeout_ms}",
            "-c idle_in_transaction_session_timeout=60000",
            "-c timezone=UTC",
        )
    )
    return create_engine(
        settings.sqlalchemy_url,
        pool_pre_ping=True,
        # Error messages (logged tracebacks, jobs.error) must not echo bound parameters: e-mail addresses,
        # client IPs, token hashes (docs/privacy/PRIVACY_REVIEW.md §8).
        hide_parameters=True,
        pool_size=pool_size or settings.database_pool_size,
        max_overflow=settings.database_max_overflow,
        pool_timeout=settings.database_pool_timeout_seconds,
        connect_args={
            "connect_timeout": settings.database_connect_timeout_seconds,
            "options": options,
            "application_name": "stockwright",
        },
    )


def bind_tenant(session: Session, org_id: uuid.UUID) -> None:
    """Scope row-level security to ``org_id`` for the rest of the current transaction."""
    session.execute(select(func.set_config("app.org_id", str(org_id), True)))


class Database:
    """Owns the engine and session factory for one process."""

    def __init__(self, engine: Engine) -> None:
        self.engine = engine
        self.sessions = sessionmaker(bind=engine, expire_on_commit=False, autoflush=True)

    @classmethod
    def from_settings(cls, settings: Settings, *, pool_size: int | None = None) -> Database:
        return cls(create_db_engine(settings, pool_size=pool_size))

    @contextmanager
    def transaction(self) -> Iterator[Session]:
        """A session inside one transaction: committed on success, rolled back on error."""
        with self.sessions() as session, session.begin():
            yield session

    @contextmanager
    def tenant_tx(self, org_id: uuid.UUID) -> Iterator[Session]:
        """A transaction in which tenant tables are visible for ``org_id`` only."""
        with self.transaction() as session:
            bind_tenant(session, org_id)
            yield session

    def current_migration(self) -> str | None:
        """The applied Alembic revision, or None for a database that was never migrated."""
        with self.engine.connect() as conn:
            if conn.execute(text("SELECT to_regclass('public.alembic_version')")).scalar() is None:
                return None
            return conn.execute(text("SELECT version_num FROM alembic_version")).scalar_one_or_none()

    def dispose(self) -> None:
        self.engine.dispose()
