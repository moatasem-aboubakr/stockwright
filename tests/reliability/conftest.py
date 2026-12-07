"""Fixtures for the reliability suite: the product API fixtures (which re-use the platform ones), so failure
injection runs against the same HTTP app, worker and throwaway PostgreSQL database as the product tests."""

from __future__ import annotations

import importlib.util
import sys
from pathlib import Path

TESTS_DIR = Path(__file__).resolve().parents[1]
for directory in (TESTS_DIR / "platform", TESTS_DIR / "product"):
    if str(directory) not in sys.path:
        sys.path.insert(0, str(directory))


def _load_product_fixtures() -> object:
    path = TESTS_DIR / "product" / "conftest.py"
    spec = importlib.util.spec_from_file_location("product_api_fixtures", path)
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
