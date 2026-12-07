"""Fixtures for the security suite.

The suite runs against the same in-process FastAPI app and throwaway PostgreSQL database (bootstrapped like
production by ``tests/db_support.py``) as the product tests, re-using their fixtures. Tests marked ``live``
target a running stack instead and are skipped unless ``STOCKWRIGHT_SECURITY_LIVE_URL`` is set
(docs/security/SECURITY_TESTING.md describes the live set-up).
"""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

import pytest

TESTS_DIR = Path(__file__).resolve().parents[1]
for directory in (TESTS_DIR / "platform", TESTS_DIR / "product", TESTS_DIR / "security"):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))


def _load_product_fixtures() -> object:
    path = TESTS_DIR / "product" / "conftest.py"
    spec = importlib.util.spec_from_file_location("security_product_fixtures", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


_product = _load_product_fixtures()
# Re-exported so pytest registers them for this directory (fixture lookup is by name).
settings = _product.settings  # type: ignore[attr-defined]
state_dir = _product.state_dir  # type: ignore[attr-defined]
platform = _product.platform  # type: ignore[attr-defined]
app = _product.app  # type: ignore[attr-defined]
owner_conn = _product.owner_conn  # type: ignore[attr-defined]
_isolated_queue_and_buckets = _product._isolated_queue_and_buckets  # type: ignore[attr-defined]
browser = _product.browser  # type: ignore[attr-defined]
new_browser = _product.new_browser  # type: ignore[attr-defined]
make_account = _product.make_account  # type: ignore[attr-defined]
make_org = _product.make_org  # type: ignore[attr-defined]


def pytest_configure(config: pytest.Config) -> None:
    config.addinivalue_line(
        "markers", "live: probes a running local stack (set STOCKWRIGHT_SECURITY_LIVE_URL); skipped otherwise"
    )
