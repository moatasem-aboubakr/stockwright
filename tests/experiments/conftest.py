"""Fixtures for the experiment-pipeline and Kaggle-packaging tests (synthetic data only).

The repository root is put on ``sys.path`` so that ``experiments`` (the pipeline package) and the scripts in
``kaggle/`` import as they do when run from a checkout. There is deliberately no ``__init__.py`` here: a
package named ``experiments`` under tests/ would shadow the real one.
"""

from __future__ import annotations

import sys
from pathlib import Path

import pytest

REPO_ROOT = Path(__file__).resolve().parents[2]
for entry in (REPO_ROOT, REPO_ROOT / "kaggle"):
    if str(entry) not in sys.path:
        sys.path.insert(0, str(entry))


def lightgbm_importable() -> tuple[bool, str]:
    try:
        import lightgbm  # noqa: F401, PLC0415 - probing the optional OpenMP runtime
    except (ImportError, OSError) as exc:
        return False, f"lightgbm cannot be loaded ({exc}); run with the libomp DYLD_LIBRARY_PATH prefix"
    return True, ""


@pytest.fixture(scope="session")
def smoke_run(tmp_path_factory: pytest.TempPathFactory) -> Path:
    """One end-to-end smoke run on the synthetic fixture, shared by the pipeline tests."""
    ok, reason = lightgbm_importable()
    if not ok:
        pytest.skip(reason)
    from experiments.run import main  # noqa: PLC0415

    runs = tmp_path_factory.mktemp("runs")
    assert main(["all", "--run-id", "smoke-test", "--smoke", "--runs-dir", str(runs)]) == 0
    return runs / "smoke-test"
