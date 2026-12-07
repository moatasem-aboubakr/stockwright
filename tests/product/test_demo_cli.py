"""The bundled demo sample, ``stockwright seed-demo`` (including the weekly replay clock) and
``stockwright openapi``."""

from __future__ import annotations

import base64
import gzip
import io
import json
import os
import uuid
from pathlib import Path
from typing import TYPE_CHECKING, Any

import pandas as pd
import psycopg
import pytest
from platform_support import PASSWORD, unique_email
from product_support import as_tenant

from stockwright import cli
from stockwright.app.config import Settings
from stockwright.app.context import Platform
from stockwright.app.db import utcnow
from stockwright.app.services import cycles, demo

if TYPE_CHECKING:
    from db_support import TestDatabase

DEMO_DIR = Path(demo.__file__).resolve().parents[1] / "demo"


def test_bundled_sample_is_small_attributed_and_free_of_customer_ids() -> None:
    lines_file = DEMO_DIR / "data" / demo.LINES_RESOURCE
    products_file = DEMO_DIR / "data" / demo.PRODUCTS_RESOURCE
    assert lines_file.stat().st_size + products_file.stat().st_size <= 400 * 1024
    lines = pd.read_csv(io.BytesIO(gzip.decompress(lines_file.read_bytes())), dtype=str)
    assert list(lines.columns) == ["order_id", "sku", "ordered_at", "quantity", "unit_price"]
    assert lines["sku"].nunique() <= 60
    products = pd.read_csv(products_file, dtype=str)
    assert set(products["sku"]) == set(lines["sku"])
    readme = (DEMO_DIR / "README.md").read_text()
    for needle in ("Online Retail II", "Daqing Chen", "10.24432/C5CG6D", "CC BY 4.0", "build_sample.py"):
        assert needle in readme
    assert (DEMO_DIR / "build_sample.py").is_file()


@pytest.fixture
def cli_env(monkeypatch: pytest.MonkeyPatch, database: TestDatabase, tmp_path: Path) -> Path:
    for name in list(os.environ):
        if name.startswith("STOCKWRIGHT_") and name != "STOCKWRIGHT_TEST_DATABASE_URL":
            monkeypatch.delenv(name)
    monkeypatch.setenv("STOCKWRIGHT_DATABASE_URL", database.app_sqlalchemy_url)
    monkeypatch.setenv("STOCKWRIGHT_ARTIFACT_DIR", str(tmp_path / "artifacts"))
    monkeypatch.setenv("STOCKWRIGHT_EMAIL_OUTBOX_DIR", str(tmp_path / "outbox"))
    monkeypatch.setenv("STOCKWRIGHT_SECRET_ENCRYPTION_KEY", base64.b64encode(os.urandom(32)).decode())
    monkeypatch.setenv("STOCKWRIGHT_PASSWORD_HASH_TIME_COST", "1")
    monkeypatch.setenv("STOCKWRIGHT_PASSWORD_HASH_MEMORY_KIB", "1024")
    monkeypatch.setenv("STOCKWRIGHT_PASSWORD_HASH_PARALLELISM", "1")
    monkeypatch.setenv("STOCKWRIGHT_LOG_JSON", "false")
    monkeypatch.setenv("STOCKWRIGHT_LOG_LEVEL", "WARNING")
    monkeypatch.setenv("STOCKWRIGHT_BACKTEST_FAMILIES", '["naive", "seasonal_naive", "moving_average"]')
    monkeypatch.setenv("STOCKWRIGHT_BACKTEST_BOOTSTRAP_RESAMPLES", "200")
    monkeypatch.setenv("STOCKWRIGHT_DECISION_SAMPLE_PATHS", "200")
    monkeypatch.setenv("STOCKWRIGHT_GATE_BOOTSTRAP_RESAMPLES", "999")
    return tmp_path


def _seed(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str], *extra: str
) -> tuple[int, Any]:
    monkeypatch.setattr("sys.stdin", io.StringIO(PASSWORD + "\n"))
    email = unique_email("demo")
    code = cli.main(["seed-demo", "--email", email, "--password-stdin", *extra])
    out = capsys.readouterr()
    return code, (json.loads(out.out) if code == 0 else out.err)


def test_openapi_needs_no_database(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    for name in list(os.environ):
        if name.startswith("STOCKWRIGHT_"):
            monkeypatch.delenv(name)
    monkeypatch.setenv("STOCKWRIGHT_DATABASE_URL", "postgresql+psycopg://nobody@127.0.0.1:1/unreachable")
    assert cli.main(["openapi"]) == 0
    document = json.loads(capsys.readouterr().out)
    paths = document["paths"]
    for path in (
        "/api/v1/orgs/{org_id}/uploads",
        "/api/v1/ingest/orders",
        "/api/v1/orgs/{org_id}/backtests/{backtest_id}/skus/{sku}",
        "/api/v1/orgs/{org_id}/models/{model_id}/promote",
        "/api/v1/orgs/{org_id}/models/{model_id}/gate-preview",
        "/api/v1/orgs/{org_id}/forecasts/{run_id}/skus/{sku}",
        "/api/v1/orgs/{org_id}/order-proposals/{proposal_id}/export.csv",
        "/api/v1/orgs/{org_id}/monitoring",
        "/api/v1/orgs/{org_id}/cycles",
    ):
        assert path in paths
    assert "BacktestSummary" in document["components"]["schemas"]


def test_seed_demo_refuses_production_and_missing_credentials(
    cli_env: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    assert cli.main(["seed-demo", "--email", unique_email()]) == 2
    assert "STOCKWRIGHT_DEMO_PASSWORD" in capsys.readouterr().err
    assert cli.main(["seed-demo"]) == 2
    assert "STOCKWRIGHT_DEMO_EMAIL" in capsys.readouterr().err
    monkeypatch.setenv("STOCKWRIGHT_ENVIRONMENT", "production")
    monkeypatch.setenv("STOCKWRIGHT_EMAIL_BACKEND", "smtp")
    monkeypatch.setenv("STOCKWRIGHT_COOKIE_SECURE", "true")
    monkeypatch.setenv("STOCKWRIGHT_APP_ORIGIN", "https://app.example.com")
    monkeypatch.setenv("STOCKWRIGHT_PASSWORD_HASH_TIME_COST", "3")
    monkeypatch.setenv("STOCKWRIGHT_PASSWORD_HASH_MEMORY_KIB", "65536")
    code, message = _seed(monkeypatch, capsys)
    assert code == 2
    assert "--force-demo" in message
    forced, summary = _seed(monkeypatch, capsys, "--force-demo", "--skip-pipeline")
    assert forced == 0
    assert summary["dataset"] == demo.DATASET


def test_seed_demo_loads_the_sample_and_the_cycle_replays_weeks(
    cli_env: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
    owner_conn: psycopg.Connection,
) -> None:
    code, summary = _seed(monkeypatch, capsys, "--skip-pipeline", "--replay-weeks", "3")
    assert code == 0, summary
    org_id = uuid.UUID(summary["org_id"])
    assert summary["products"]["status"] == "accepted"
    assert summary["products"]["rows_accepted"] == 42
    assert summary["orders"]["status"] == "accepted"
    assert summary["inventory"]["rows_accepted"] == 42
    assert "pipeline" not in summary
    assert owner_conn.execute(
        "SELECT demo_dataset FROM organizations WHERE id = %s", (org_id,)
    ).fetchone() == (demo.DATASET,)
    as_tenant(owner_conn, org_id)
    before = owner_conn.execute("SELECT max(week), count(DISTINCT week) FROM demand_weekly").fetchone()
    assert before is not None
    assert str(before[0]) == summary["loaded_through"]
    assert owner_conn.execute(
        "SELECT count(*) FROM order_lines WHERE customer_ref IS NOT NULL"
    ).fetchone() == (0,)

    settings = Settings()
    platform = Platform.build(settings)
    try:
        first = cycles.run_cycle(platform.database, settings, org_id, job_id=None, now=utcnow())
        assert first["demo"]["advanced"] is True
        assert first["forecast"] == {"skipped": "no_champion"}
        after = owner_conn.execute("SELECT max(week) FROM demand_weekly").fetchone()
        assert after is not None
        assert after[0] > before[0]
        assert str(after[0]) == first["demo"]["week"]
        snapshots = owner_conn.execute("SELECT count(DISTINCT as_of) FROM inventory_snapshots").fetchone()
        assert snapshots == (2,)
        # A retried cycle never ingests a week twice; the replay ends with the sample.
        weeks = [first["demo"]["week"]]
        for _ in range(3):
            step = cycles.run_cycle(platform.database, settings, org_id, job_id=None, now=utcnow())
            weeks.append(step["demo"].get("week"))
        assert len(set(weeks[:3])) == 3
        assert weeks[3] is None
    finally:
        platform.database.dispose()


def test_seed_demo_runs_the_pipeline(
    cli_env: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    code, summary = _seed(monkeypatch, capsys)
    assert code == 0, summary
    pipeline = summary["pipeline"]
    assert pipeline["backtest"]["best_model"] in {"naive", "seasonal_naive", "moving_average"}
    assert pipeline["gate"]["outcome"] in {"promote", "keep", "insufficient_data"}
    if pipeline["gate"]["outcome"] == "promote":
        assert pipeline["forecast"]["skus"] > 0
        assert uuid.UUID(pipeline["proposal_id"])
    else:
        assert "note" in pipeline
    again_code, message = _seed_existing(monkeypatch, capsys)
    assert again_code == 1
    assert "already exists" in message


def _seed_existing(monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]) -> tuple[int, str]:
    email = unique_email("taken")
    monkeypatch.setattr("sys.stdin", io.StringIO(PASSWORD + "\n"))
    assert cli.main(["seed-demo", "--email", email, "--password-stdin", "--skip-pipeline"]) == 0
    capsys.readouterr()
    monkeypatch.setattr("sys.stdin", io.StringIO(PASSWORD + "\n"))
    code = cli.main(["seed-demo", "--email", email, "--password-stdin", "--skip-pipeline"])
    return code, capsys.readouterr().err


def _replay_uploads(owner_conn: psycopg.Connection[Any], org_id: uuid.UUID, prefix: str) -> list[str]:
    as_tenant(owner_conn, org_id)
    rows = owner_conn.execute(
        "SELECT filename FROM uploads WHERE filename LIKE %s ORDER BY filename", (f"{prefix}%",)
    ).fetchall()
    return [row[0] for row in rows]


@pytest.mark.parametrize("failing_step", ["score_forecasts", "rolled_inventory"])
def test_a_retried_cycle_job_finishes_its_replay_week_instead_of_advancing_again(
    request: pytest.FixtureRequest,
    settings: Settings,
    owner_conn: psycopg.Connection[Any],
    monkeypatch: pytest.MonkeyPatch,
    failing_step: str,
) -> None:
    from stockwright.app.services import monitoring  # noqa: PLC0415
    from stockwright.app.services.jobs import enqueue  # noqa: PLC0415

    # The product test settings cap uploads below the bundled sample's size; use the default limits here.
    limits = ("max_upload_bytes", "upload_max_decompressed_bytes", "upload_max_rows")
    settings = settings.model_copy(update={name: Settings.model_fields[name].default for name in limits})
    platform = Platform.build(settings)
    request.addfinalizer(platform.database.dispose)
    summary = demo.seed_demo(
        platform,
        demo.SeedOptions(
            email=unique_email("retry"),
            password=PASSWORD,
            display_name="Retry",
            org_name="Retry demo",
            replay_weeks=4,
            run_pipeline=False,
        ),
    )
    org_id = uuid.UUID(summary["org_id"])
    assert summary["orders"]["status"] == "accepted", summary["orders"]
    with platform.database.transaction() as db:
        job_id = enqueue(db, "weekly_cycle", org_id=org_id, payload={}).id

    # A transient failure after the order lines of the new week were committed (a retryable error).
    target, name = (
        (monitoring, "score_forecasts") if failing_step == "score_forecasts" else (demo, "_rolled_inventory")
    )
    real = getattr(target, name)
    calls = {"n": 0}

    def flaky(*args: Any, **kwargs: Any) -> Any:
        calls["n"] += 1
        if calls["n"] == 1:
            raise RuntimeError("transient failure")
        return real(*args, **kwargs)

    monkeypatch.setattr(target, name, flaky)
    with pytest.raises(RuntimeError):
        cycles.run_cycle(platform.database, settings, org_id, job_id=job_id, now=utcnow())
    retry = cycles.run_cycle(platform.database, settings, org_id, job_id=job_id, now=utcnow())

    replays = _replay_uploads(owner_conn, org_id, "demo-replay-")
    assert len(replays) == 1, replays
    assert replays == [f"demo-replay-{retry['demo']['week']}.csv"]
    assert _replay_uploads(owner_conn, org_id, "demo-inventory-2") == [
        f"demo-inventory-{retry['demo']['week']}.csv"
    ]
    as_tenant(owner_conn, org_id)
    as_of = owner_conn.execute("SELECT DISTINCT as_of FROM inventory_snapshots ORDER BY as_of").fetchall()
    week = pd.Timestamp(retry["demo"]["week"])
    assert [row[0] for row in as_of][-1] == (week + pd.Timedelta(days=6)).date()
    assert len(as_of) == 2
