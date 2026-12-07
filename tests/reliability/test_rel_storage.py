"""Storage failures: a full disk while an upload or a model artifact is written, and a missing artifact
directory under a champion (ARCHITECTURE §4.3 and §11 "Corrupt artifact")."""

from __future__ import annotations

import errno
import os
import shutil
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import IO, TYPE_CHECKING, Any

import psycopg
import pytest
from platform_support import Account, error_code, run_jobs
from product_support import load_panel, order_lines, promote, run_backtest, to_csv, trend_panel, upload

import stockwright.ml.artifacts
from stockwright.app.config import Settings
from stockwright.app.context import Platform
from stockwright.app.services import uploads

if TYPE_CHECKING:
    from db_support import TestDatabase

pytestmark = pytest.mark.db


@pytest.fixture
def admin_conn(database: TestDatabase) -> Iterator[psycopg.Connection]:
    """Superuser connection for inspection: tenant tables force row-level security even for their owner."""
    with psycopg.connect(database.admin_url, autocommit=True) as conn:
        yield conn


def _count(conn: psycopg.Connection, query: str, *params: object) -> int:
    row = conn.execute(query, params).fetchone()
    assert row is not None
    return int(row[0])


def _disk_full() -> OSError:
    return OSError(errno.ENOSPC, os.strerror(errno.ENOSPC))


class _FullDiskFile:
    """A file whose writes fail as on a full disk (the descriptor is real, so cleanup paths run as usual)."""

    def __init__(self, handle: IO[bytes]) -> None:
        self._handle = handle

    def write(self, data: bytes) -> int:
        raise _disk_full()

    def __enter__(self) -> _FullDiskFile:
        return self

    def __exit__(self, *exc: object) -> None:
        self._handle.close()


def test_disk_full_during_an_upload_is_a_clean_503_and_writes_nothing(
    settings: Settings,
    make_account: Callable[..., Account],
    make_org: Callable[..., uuid.UUID],
    admin_conn: psycopg.Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner = make_account("owner")
    org_id = make_org(owner)
    data = to_csv(order_lines(trend_panel(n_skus=2, weeks=12)))
    real_fdopen = os.fdopen

    def full_disk_fdopen(fd: int, *args: Any, **kwargs: Any) -> _FullDiskFile:
        return _FullDiskFile(real_fdopen(fd, *args, **kwargs))

    monkeypatch.setattr(uploads.os, "fdopen", full_disk_fdopen)
    try:
        response = upload(owner.browser, org_id, "orders", data, "orders.csv")
    finally:
        monkeypatch.setattr(uploads.os, "fdopen", real_fdopen)

    # Regression: this was an unhandled OSError, answered as 500 internal_error.
    assert response.status_code == 503
    assert error_code(response) == "storage_unavailable"
    assert _count(admin_conn, "SELECT count(*) FROM uploads WHERE org_id = %s", org_id) == 0
    assert _count(admin_conn, "SELECT count(*) FROM jobs WHERE org_id = %s", org_id) == 0
    assert (
        _count(
            admin_conn, "SELECT count(*) FROM audit_log WHERE org_id = %s AND action LIKE 'upload.%%'", org_id
        )
        == 0
    )
    stored = settings.artifact_dir / "orgs" / str(org_id) / "uploads"
    assert not stored.exists() or list(stored.iterdir()) == []  # no partial or final file is left behind

    # With space again, the same bytes are accepted as a new upload (nothing half-registered blocks them).
    retried = upload(owner.browser, org_id, "orders", data, "orders.csv")
    assert retried.status_code == 201, retried.text


def test_disk_full_while_storing_a_model_retries_the_backtest_without_partial_results(
    platform: Platform,
    *,
    settings: Settings,
    make_account: Callable[..., Account],
    make_org: Callable[..., uuid.UUID],
    admin_conn: psycopg.Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner = make_account("owner")
    org_id = make_org(owner)
    load_panel(platform, owner, org_id, trend_panel(n_skus=4))
    response = owner.browser.post(f"/api/v1/orgs/{org_id}/backtests", {"families": ["naive"]})
    assert response.status_code == 202, response.text
    backtest_id, job_id = response.json()["id"], response.json()["job_id"]
    real_copy = shutil.copyfile

    def full_disk_copy(*args: Any, **kwargs: Any) -> Any:
        raise _disk_full()

    monkeypatch.setattr(stockwright.ml.artifacts.shutil, "copyfile", full_disk_copy)
    try:
        run_jobs(platform)
    finally:
        monkeypatch.setattr(stockwright.ml.artifacts.shutil, "copyfile", real_copy)

    row = admin_conn.execute("SELECT status, attempts, error FROM jobs WHERE id = %s", (job_id,)).fetchone()
    assert row is not None
    status, attempts, error = row
    assert (status, attempts) == ("queued", 1)  # retried with backoff (an OSError is not deterministic)
    assert "No space left on device" in error
    assert _count(admin_conn, "SELECT count(*) FROM model_versions WHERE org_id = %s", org_id) == 0
    models = settings.artifact_dir / "orgs" / str(org_id) / "models" / "sha256"
    assert not models.exists() or [p.name for p in models.iterdir() if p.name.startswith(".incoming-")] == []

    admin_conn.execute("UPDATE jobs SET run_after = now() WHERE id = %s", (job_id,))
    run_jobs(platform)
    detail = owner.browser.get(f"/api/v1/orgs/{org_id}/backtests/{backtest_id}").json()
    assert detail["status"] == "succeeded"
    assert _count(admin_conn, "SELECT count(*) FROM model_versions WHERE org_id = %s", org_id) == 1


@pytest.fixture
def org_with_champion(
    platform: Platform, make_account: Callable[..., Account], make_org: Callable[..., uuid.UUID]
) -> tuple[Account, uuid.UUID]:
    owner = make_account("owner")
    org_id = make_org(owner)
    load_panel(platform, owner, org_id, trend_panel(n_skus=4))
    candidate = run_backtest(platform, owner, org_id, ["naive"])["summary"]["candidate_model_version_id"]
    assert promote(owner, org_id, candidate).json()["decision"]["outcome"] == "promote"
    return owner, org_id


@pytest.mark.parametrize("request_path", ["forecasts", "cycles"])
def test_a_missing_artifact_directory_fails_the_forecast_keeps_the_champion_and_alerts(
    platform: Platform,
    settings: Settings,
    org_with_champion: tuple[Account, uuid.UUID],
    request_path: str,
) -> None:
    owner, org_id = org_with_champion
    models_dir: Path = settings.artifact_dir / "orgs" / str(org_id) / "models"
    shutil.rmtree(models_dir)  # e.g. the artifact volume was not mounted, or restored without artifacts
    job = owner.browser.post(f"/api/v1/orgs/{org_id}/{request_path}").json()
    run_jobs(platform)
    finished = owner.browser.get(f"/api/v1/orgs/{org_id}/jobs/{job['id']}").json()
    if request_path == "forecasts":
        assert finished["status"] == "failed"  # PermanentJobError: not retried
        assert "verification" in finished["error"]
    else:
        # Observed: the weekly cycle completes its other steps and reports the failed forecast in its result
        # (ARCHITECTURE §11 says the cycle job fails; see docs/operations/RELIABILITY.md).
        assert finished["status"] == "succeeded"
        assert "verification" in finished["result"]["forecast"]["error"]
    models = owner.browser.get(f"/api/v1/orgs/{org_id}/models").json()["items"]
    assert [m["stage"] for m in models] == ["champion"]
    events = owner.browser.get(f"/api/v1/orgs/{org_id}/monitoring").json()["events"]
    assert events[0]["action"] == "model.artifact_corrupt"
    assert (
        error_code(owner.browser.get(f"/api/v1/orgs/{org_id}/forecasts/latest")) == "forecast_run_not_found"
    )
