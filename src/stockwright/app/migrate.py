"""Programmatic Alembic entry points used by ``stockwright migrate`` and the test suite.

Migrations must run as the schema owner (stockwright_owner); the runtime role cannot create tables.
"""

from __future__ import annotations

from pathlib import Path

from alembic import command
from alembic.config import Config
from alembic.script import ScriptDirectory

import stockwright

# src/stockwright/__init__.py -> repository root (source checkouts and the container image).
_DEFAULT_MIGRATIONS_DIR = Path(stockwright.__file__).resolve().parents[2] / "migrations"


def alembic_config(database_url: str, migrations_dir: Path | None = None) -> Config:
    directory = migrations_dir or _DEFAULT_MIGRATIONS_DIR
    if not (directory / "env.py").is_file():
        raise FileNotFoundError(
            f"Alembic migrations not found at {directory}; set STOCKWRIGHT_MIGRATIONS_DIR"
        )
    config = Config()
    config.set_main_option("script_location", str(directory))
    config.attributes["database_url"] = database_url
    return config


def upgrade(database_url: str, revision: str = "head", migrations_dir: Path | None = None) -> None:
    command.upgrade(alembic_config(database_url, migrations_dir), revision)


def script_heads(migrations_dir: Path | None = None) -> tuple[str, ...]:
    config = alembic_config("postgresql+psycopg://unused", migrations_dir)
    return tuple(ScriptDirectory.from_config(config).get_heads())
