"""Alembic environment. Runs as the schema owner (stockwright_owner).

The database URL comes from ``config.attributes["database_url"]`` (set by ``stockwright.app.migrate``) or,
for the plain ``alembic`` CLI, from ``STOCKWRIGHT_MIGRATION_DATABASE_URL``.
"""

from __future__ import annotations

from alembic import context
from sqlalchemy import create_engine, pool

from stockwright.app.config import Settings
from stockwright.app.models import Base

config = context.config
target_metadata = Base.metadata


def _database_url() -> str:
    url = config.attributes.get("database_url")
    if isinstance(url, str):
        return url
    configured = Settings().migration_database_url
    if configured is None:
        raise RuntimeError("set STOCKWRIGHT_MIGRATION_DATABASE_URL to the owner-role database URL")
    return configured.get_secret_value()


def run_migrations_offline() -> None:
    context.configure(url=_database_url(), target_metadata=target_metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()


def run_migrations_online() -> None:
    engine = create_engine(_database_url(), poolclass=pool.NullPool)
    with engine.connect() as connection:
        context.configure(connection=connection, target_metadata=target_metadata, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()
    engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    run_migrations_online()
