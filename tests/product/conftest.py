"""Fixtures for product tests: the platform API fixtures (re-used from tests/platform) with product settings
small enough for a laptop (fast model families, few bootstrap resamples, small upload limits)."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path
from typing import TYPE_CHECKING

import pytest
from pydantic import SecretStr

PLATFORM_DIR = Path(__file__).resolve().parents[1] / "platform"
if str(PLATFORM_DIR) not in sys.path:
    sys.path.insert(0, str(PLATFORM_DIR))

from platform_support import ORIGIN  # noqa: E402 - needs the platform test directory on sys.path
from product_support import MAX_DECOMPRESSED_BYTES, MAX_UPLOAD_BYTES  # noqa: E402

import stockwright.app.worker.product_handlers  # noqa: E402, F401 - registers the product job handlers
from stockwright.app.config import Settings  # noqa: E402

if TYPE_CHECKING:
    from db_support import TestDatabase


def _load_platform_fixtures() -> object:
    spec = importlib.util.spec_from_file_location("platform_api_fixtures", PLATFORM_DIR / "conftest.py")
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_platform = _load_platform_fixtures()
# Re-exported so pytest registers them for this directory (fixture lookup is by name).
state_dir = _platform.state_dir  # type: ignore[attr-defined]
platform = _platform.platform  # type: ignore[attr-defined]
app = _platform.app  # type: ignore[attr-defined]
owner_conn = _platform.owner_conn  # type: ignore[attr-defined]
_isolated_queue_and_buckets = _platform._isolated_queue_and_buckets  # type: ignore[attr-defined]
browser = _platform.browser  # type: ignore[attr-defined]
new_browser = _platform.new_browser  # type: ignore[attr-defined]
make_account = _platform.make_account  # type: ignore[attr-defined]
make_org = _platform.make_org  # type: ignore[attr-defined]

MAX_ROWS = 5_000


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
        password_hash_time_cost=1,
        password_hash_memory_kib=1024,
        password_hash_parallelism=1,
        log_json=False,
        log_level="WARNING",
        database_pool_size=5,
        max_upload_bytes=MAX_UPLOAD_BYTES,
        upload_max_decompressed_bytes=MAX_DECOMPRESSED_BYTES,
        upload_max_rows=MAX_ROWS,
        backtest_families=("naive", "seasonal_naive", "moving_average"),
        backtest_scored_origins=12,
        backtest_selection_origins=4,
        backtest_warmup_origins=2,
        backtest_min_history_weeks=8,
        backtest_bootstrap_resamples=200,
        decision_sample_paths=200,
        gate_bootstrap_resamples=999,
        monitor_min_observations=20,
    )
