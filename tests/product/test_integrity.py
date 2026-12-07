"""Regression tests for the ML and product integrity fixes.

Covered: family selection on a window separate from the held-out evaluation, the read-only gate preview before
the admin's approval, sanitised monitoring events for readers, closure weeks left out of live coverage,
rollback notices queued as retried e-mail jobs in the rollback's transaction, and simultaneous backtest
requests serialised on the organisation row."""

from __future__ import annotations

import json
import threading
import time
import uuid
from collections.abc import Callable
from datetime import date, datetime, timedelta
from typing import Any

import numpy as np
import pandas as pd
import psycopg
import pytest
from platform_support import Account, Browser, error_code, outbox_messages, run_jobs
from product_support import as_tenant, bearer, create_key, load_panel, promote, run_backtest, trend_panel

from stockwright.app.config import Settings
from stockwright.app.context import Platform
from stockwright.app.db import utcnow
from stockwright.app.errors import ConflictError
from stockwright.app.models import (
    DemandWeekly,
    ForecastRun,
    ForecastValue,
    ModelStage,
    ModelVersion,
    MonitorPoint,
    Product,
    Role,
    User,
)
from stockwright.app.services import backtests, cycles, monitoring
from stockwright.app.services.access import OrgAccess, Principal
from stockwright.app.worker import handlers as platform_handlers
from stockwright.ml.constants import LEVELS

# --- 1. selection on its own window, metrics and gate evidence on the held-out window -----------------------


def _regime_change_panel(n_skus: int = 6, weeks: int = 72, change: int = 52) -> pd.DataFrame:
    """Stationary noise up to ``change`` (an 8-week moving average beats naive), then a steep trend (naive
    beats the lagging moving average)."""
    rng = np.random.default_rng(11)
    start = pd.Timestamp("2025-01-06")
    rows = []
    for i in range(n_skus):
        level = rng.uniform(20, 40)
        for t in range(weeks):
            trend = 6.0 * (t - change) if t > change else 0.0
            y = max(0.0, round(level + trend + rng.normal(0, 4.0)))
            rows.append(
                {"sku": f"S{i}", "week": start + pd.Timedelta(weeks=t), "y": y, "price": 2.0, "closed": False}
            )
    frame = pd.DataFrame(rows)
    frame["week"] = frame["week"].astype("datetime64[ns]")
    return frame


def test_family_is_selected_on_the_selection_window_and_reported_on_held_out_origins() -> None:
    demand = _regime_change_panel()
    protocol = backtests.Protocol(
        families=("naive", "moving_average"),
        scored_origins=12,
        warmup_origins=2,
        selection_origins=4,
        min_history_weeks=8,
        bootstrap_resamples=200,
        sample_paths=200,
    )
    computation = backtests.compute_backtest(demand, None, protocol, None)
    try:
        summary = computation.summary
        data = summary.data
        # Windows: 2 warm-up, 4 selection, 12 evaluation; the evaluation starts at the regime change.
        assert data.origins == data.origins[:2] + data.selection_origins + data.evaluation_origins
        assert data.scored_origins == data.evaluation_origins
        assert data.selection_cutoff == data.evaluation_origins[0] == date(2026, 1, 5)  # week 52
        rows = {row.model: row for row in summary.families}
        # The moving average wins where the family is chosen (stationary weeks before the cutoff)...
        assert rows["moving_average"].selection_sql is not None
        assert rows["naive"].selection_sql is not None
        assert rows["moving_average"].selection_sql < rows["naive"].selection_sql
        assert summary.headline.best_model == "moving_average"
        assert computation.best_family == "moving_average"
        # ...and the held-out report shows it losing to naive on the trend: nothing was picked on these weeks.
        assert rows["naive"].sql is not None
        assert rows["moving_average"].sql is not None
        assert rows["naive"].sql < rows["moving_average"].sql
        assert summary.headline.sql.estimate == pytest.approx(rows["moving_average"].sql, rel=1e-9)
        # The gate's evidence holds the evaluation origins only.
        evaluation = pd.read_parquet(computation.model_dir / backtests.EVALUATION_FILE)
        stored = sorted(pd.to_datetime(evaluation["origin"]).dt.date.unique())
        assert stored == data.evaluation_origins
        assert computation.model_metrics["evaluation_origins"] == [
            data.evaluation_origins[0].isoformat(),
            data.evaluation_origins[-1].isoformat(),
        ]
    finally:
        computation.cleanup()


def test_selection_rows_never_include_a_week_the_evaluation_scores() -> None:
    origins = tuple(pd.Timestamp("2026-01-05") + pd.Timedelta(weeks=k) for k in range(6))
    rows = pd.DataFrame(
        [
            {"origin": o, "h": h, "week": o + pd.Timedelta(weeks=h), "model": "m"}
            for o in origins
            for h in range(1, 9)
        ]
    )
    selection, evaluation = origins[:3], origins[3:]
    chosen = backtests.selection_rows(rows, selection, evaluation)
    assert set(chosen["origin"]) == set(selection)
    assert chosen["week"].max() == evaluation[0]
    # origin k of the selection window keeps the horizons up to the cutoff: 3 + 2 + 1 rows
    assert len(chosen) == 6


# --- 2. gate preview (read only) before the admin's approval ------------------------------------------------


def test_gate_preview_is_read_only_and_open_to_readers(
    platform: Platform,
    make_account: Callable[..., Account],
    make_org: Callable[..., uuid.UUID],
    new_browser: Callable[[], Browser],
    owner_conn: psycopg.Connection,
) -> None:
    owner, viewer, stranger = make_account("owner"), make_account("viewer"), make_account("stranger")
    org_id = make_org(owner, {Role.VIEWER: [viewer]})
    load_panel(platform, owner, org_id, trend_panel(n_skus=4))
    candidate = run_backtest(platform, owner, org_id, ["naive"])["summary"]["candidate_model_version_id"]
    path = f"/api/v1/orgs/{org_id}/models/{candidate}/gate-preview"
    key = create_key(owner, org_id, ["read"])
    tenant = as_tenant(owner_conn, org_id)
    audit_before = tenant.execute("SELECT count(*) FROM audit_log WHERE org_id = %s", (org_id,)).fetchone()

    seen = viewer.browser.get(path)
    assert seen.status_code == 200, seen.text
    preview = seen.json()
    assert preview["outcome"] == "promote"
    assert preview["would_promote"] is True
    assert preview["look"] == 1
    assert preview["champion_id"] is None
    by_key = new_browser().client.get(path, headers=bearer(key))
    assert by_key.status_code == 200, by_key.text
    assert by_key.json() == preview  # deterministic: same evidence, look and seed
    assert error_code(stranger.browser.get(path)) == "org_not_found"
    # Nothing was decided, recorded or audited; the candidate is untouched; a viewer cannot approve.
    decisions = tenant.execute("SELECT count(*) FROM gate_decisions WHERE org_id = %s", (org_id,)).fetchone()
    assert decisions == (0,)
    stage = tenant.execute("SELECT stage FROM model_versions WHERE id = %s", (candidate,)).fetchone()
    assert stage == ("candidate",)
    after = tenant.execute("SELECT count(*) FROM audit_log WHERE org_id = %s", (org_id,)).fetchone()
    assert after == audit_before
    assert error_code(promote(viewer, org_id, candidate)) == "forbidden"

    # The owner's approval re-runs the gate and records the same numbers with approved_by.
    approved = promote(owner, org_id, candidate).json()["decision"]
    assert approved["outcome"] == "promote"
    assert approved["p_value"] == pytest.approx(preview["p_value"])
    assert approved["approved_by"] == str(owner.user_id)
    assert error_code(viewer.browser.get(path)) == "invalid_stage"
    missing = viewer.browser.get(f"/api/v1/orgs/{org_id}/models/{uuid.uuid4()}/gate-preview")
    assert missing.status_code == 404


# --- 3. monitoring events for readers carry no internal error text ------------------------------------------


def test_monitoring_events_are_sanitised_for_viewers_and_read_keys(
    platform: Platform,
    make_account: Callable[..., Account],
    make_org: Callable[..., uuid.UUID],
    new_browser: Callable[[], Browser],
    owner_conn: psycopg.Connection,
) -> None:
    owner, viewer = make_account("owner"), make_account("viewer")
    org_id = make_org(owner, {Role.VIEWER: [viewer]})
    load_panel(platform, owner, org_id, trend_panel(n_skus=4))
    candidate = run_backtest(platform, owner, org_id, ["naive"])["summary"]["candidate_model_version_id"]
    assert promote(owner, org_id, candidate).json()["decision"]["outcome"] == "promote"
    digest = next(
        m["artifact_digest"] for m in owner.browser.get(f"/api/v1/orgs/{org_id}/models").json()["items"]
    )
    root = platform.settings.artifact_dir / "orgs" / str(org_id)
    (root / "models" / "sha256" / digest / "content" / "model.json").write_text('{"tampered": true}')
    owner.browser.post(f"/api/v1/orgs/{org_id}/forecasts")
    run_jobs(platform)

    # The audit log (admin only) keeps the verification error...
    logged = (
        as_tenant(owner_conn, org_id)
        .execute(
            "SELECT details FROM audit_log WHERE org_id = %s AND action = 'model.artifact_corrupt'", (org_id,)
        )
        .fetchone()
    )
    assert logged is not None
    error_text = logged[0]["error"]
    assert error_text

    # ...the monitoring view for a viewer and a read key does not.
    key = create_key(owner, org_id, ["read"])
    for response in (
        viewer.browser.get(f"/api/v1/orgs/{org_id}/monitoring"),
        new_browser().client.get(f"/api/v1/orgs/{org_id}/monitoring", headers=bearer(key)),
    ):
        assert response.status_code == 200, response.text
        events = response.json()["events"]
        corrupt = next(e for e in events if e["action"] == "model.artifact_corrupt")
        assert corrupt["model_version_id"] == candidate
        assert corrupt["outcome"] == "artifact_failed_verification"
        assert corrupt["details"] == {}
        promoted = next(e for e in events if e["action"] == "model.promoted")
        assert promoted["model_version_id"] == candidate
        assert promoted["previous_champion_id"] is None
        rendered = json.dumps(events)
        assert error_text not in rendered
        assert "p_value" not in rendered
        assert set(corrupt) == {
            "created_at",
            "action",
            "target_id",
            "model_version_id",
            "previous_champion_id",
            "restored_model_version_id",
            "outcome",
            "reason",
            "details",
        }


# --- 4. closure weeks are not scored as coverage misses -----------------------------------------------------

WEEK0 = date(2026, 1, 5)  # a Monday


def _seed_scored_forecast(platform: Platform, org_id: uuid.UUID, *, closed_weeks: set[int]) -> uuid.UUID:
    """Two SKUs, 20 weeks of demand around 10 (weeks in ``closed_weeks`` are closures with zero demand), a
    champion and one forecast run at week 15 whose intervals [8, 12] hold every open week's actual."""
    quantiles = [float(np.interp(q, [0.0, 0.1, 0.5, 0.9, 1.0], [5.0, 8.0, 10.0, 12.0, 15.0])) for q in LEVELS]
    with platform.database.tenant_tx(org_id) as db:
        version = ModelVersion(
            org_id=org_id,
            family="naive",
            params={},
            stage=ModelStage.CHAMPION.value,
            data_hash="0" * 64,
            code_version="test",
        )
        db.add(version)
        for sku in ("A", "B"):
            db.add(Product(org_id=org_id, sku=sku))
        db.flush()
        for t in range(20):
            closed = t in closed_weeks
            for k, sku in enumerate(("A", "B")):
                db.add(
                    DemandWeekly(
                        org_id=org_id,
                        sku=sku,
                        week=WEEK0 + timedelta(weeks=t),
                        quantity=0.0 if closed else float(9 + (t + k) % 3),
                        mean_price=None if closed else 2.0,
                        closed=closed,
                    )
                )
        run = ForecastRun(org_id=org_id, model_version_id=version.id, origin=WEEK0 + timedelta(weeks=15))
        db.add(run)
        db.flush()
        for h in range(1, 5):
            for sku in ("A", "B"):
                db.add(
                    ForecastValue(
                        org_id=org_id,
                        run_id=run.id,
                        sku=sku,
                        h=h,
                        week=WEEK0 + timedelta(weeks=15 + h),
                        quantiles=quantiles,
                    )
                )
        return version.id


def test_closure_weeks_are_left_out_of_live_coverage(
    platform: Platform, make_account: Callable[..., Account], make_org: Callable[..., uuid.UUID]
) -> None:
    owner = make_account("owner")
    org_id = make_org(owner)
    version_id = _seed_scored_forecast(platform, org_id, closed_weeks={17})
    with platform.database.tenant_tx(org_id) as db:
        assert monitoring.score_forecasts(db, org_id) == 4
    with platform.database.tenant_tx(org_id) as db:
        points = {p.week: p for p in monitoring.points_for(db, org_id, version_id)}
        assert sorted(points) == [WEEK0 + timedelta(weeks=w) for w in (16, 17, 18, 19)]
        closure = points[WEEK0 + timedelta(weeks=17)]
        assert (closure.n, closure.coverage80, closure.coverage95, closure.sql) == (0, None, None, None)
        for week in (16, 18, 19):
            open_week = points[WEEK0 + timedelta(weeks=week)]
            assert (open_week.n, open_week.coverage80) == (2, 1.0)
        # The breach rule never sees the closure: only three usable weeks, fewer than the window of four.
        history = [(p.week, p.coverage80, p.n) for p in points.values()]
        assert monitoring.breach_check(history, window=4, alpha=0.01, min_observations=1) is None
    # Scored weeks, closures included, are not scored again.
    with platform.database.tenant_tx(org_id) as db:
        assert monitoring.score_forecasts(db, org_id) == 0


def test_monitoring_filter_on_another_version_keeps_the_champion_and_its_breach_check(
    platform: Platform, make_account: Callable[..., Account], make_org: Callable[..., uuid.UUID]
) -> None:
    owner = make_account("owner")
    org_id = make_org(owner)
    champion_id = _seed_scored_forecast(platform, org_id, closed_weeks=set())
    with platform.database.tenant_tx(org_id) as db:
        assert monitoring.score_forecasts(db, org_id) == 4
        rejected = ModelVersion(
            org_id=org_id,
            family="moving_average",
            params={},
            stage=ModelStage.REJECTED.value,
            data_hash="1" * 64,
            code_version="test",
        )
        db.add(rejected)
        db.flush()
        rejected_id = rejected.id
    # Four scored weeks of two SKUs: enough for the breach check once the minimum is lowered to one.
    settings = platform.settings.model_copy(update={"monitor_min_observations": 1})
    with platform.database.tenant_tx(org_id) as db:
        unfiltered = monitoring.overview(db, settings, org_id, model_version_id=None)
        filtered = monitoring.overview(db, settings, org_id, model_version_id=rejected_id)
    assert unfiltered["champion_id"] == str(champion_id)
    assert unfiltered["current"] is not None
    # The filter narrows the series, not the organisation's champion or its breach check.
    assert filtered["champion_id"] == str(champion_id)
    assert filtered["current"] == unfiltered["current"]
    assert all(s["model_version_id"] != str(champion_id) for s in filtered["series"])


# --- 5. rollback notices go through the send_email job, in the rollback's transaction -----------------------


class _FailingBackend:
    def send(self, message: Any) -> None:
        raise ConnectionError("smtp unavailable")


def test_rollback_notices_are_queued_with_the_rollback_and_retried(
    platform: Platform,
    make_account: Callable[..., Account],
    make_org: Callable[..., uuid.UUID],
    owner_conn: psycopg.Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner, admin, analyst = make_account("owner"), make_account("admin"), make_account("analyst")
    org_id = make_org(owner, {Role.ADMIN: [admin], Role.ANALYST: [analyst]})
    with platform.database.tenant_tx(org_id) as db:
        previous = ModelVersion(
            org_id=org_id,
            family="naive",
            stage=ModelStage.ARCHIVED.value,
            data_hash="0" * 64,
            code_version="test",
        )
        db.add(previous)
        db.flush()
        champion = ModelVersion(
            org_id=org_id,
            family="moving_average",
            stage=ModelStage.CHAMPION.value,
            data_hash="1" * 64,
            code_version="test",
            parent_id=previous.id,
        )
        db.add(champion)
        db.flush()
        for t in range(4):  # 4 weeks at 10 % coverage of 10 SKUs: a clear breach
            db.add(
                MonitorPoint(
                    org_id=org_id,
                    model_version_id=champion.id,
                    week=WEEK0 + timedelta(weeks=t),
                    coverage80=0.1,
                    coverage95=0.2,
                    sql=1.0,
                    n=10,
                )
            )
        champion_id, previous_id = champion.id, previous.id

    settings = platform.settings
    monkeypatch.setattr(platform_handlers, "build_email_backend", lambda _settings: _FailingBackend())
    outcome = cycles._check_and_rollback(platform.database, settings, org_id, utcnow())
    assert outcome["rolled_back"] is True
    assert outcome["restored_model_version_id"] == str(previous_id)
    assert outcome["notified"] == 2  # owner and admin, not the analyst
    queued = owner_conn.execute(
        "SELECT payload->>'user_id', status, idempotency_key FROM jobs "
        "WHERE org_id = %s AND kind = 'send_email' ORDER BY payload->>'user_id'",
        (org_id,),
    ).fetchall()
    assert sorted(row[0] for row in queued) == sorted([str(owner.user_id), str(admin.user_id)])
    assert {row[1] for row in queued} == {"queued"}
    assert all(row[2].startswith(f"model_rolled_back:{champion_id}:") for row in queued)

    # A delivery failure is retried by the queue instead of being lost.
    assert run_jobs(platform) == 2
    retried = owner_conn.execute(
        "SELECT status, attempts, error IS NOT NULL FROM jobs WHERE org_id = %s AND kind = 'send_email'",
        (org_id,),
    ).fetchall()
    assert retried == [("queued", 1, True)] * 2
    assert outbox_messages(settings.email_outbox_dir, admin.email) == []

    monkeypatch.undo()
    owner_conn.execute(
        "UPDATE jobs SET run_after = now() WHERE org_id = %s AND kind = 'send_email'", (org_id,)
    )
    assert run_jobs(platform) == 2
    for account in (owner, admin):
        notices = outbox_messages(settings.email_outbox_dir, account.email)
        assert len(notices) == 1
        assert "rolled back" in str(notices[0]["Subject"])
    assert outbox_messages(settings.email_outbox_dir, analyst.email) == []
    # The rollback itself committed with the notices.
    stages = dict(
        as_tenant(owner_conn, org_id)
        .execute("SELECT id, stage FROM model_versions WHERE org_id = %s", (org_id,))
        .fetchall()
    )
    assert stages == {champion_id: "rejected", previous_id: "champion"}


# --- 8. simultaneous backtest requests are serialised on the organisation row -------------------------------


def test_simultaneous_backtest_requests_are_serialised(
    platform: Platform,
    settings: Settings,
    make_account: Callable[..., Account],
    make_org: Callable[..., uuid.UUID],
    owner_conn: psycopg.Connection,
) -> None:
    owner = make_account("owner")
    org_id = make_org(owner)
    load_panel(platform, owner, org_id, trend_panel(n_skus=2))
    with platform.database.transaction() as db:
        user = db.get_one(User, owner.user_id)
        db.expunge(user)
    access = OrgAccess(
        org_id=org_id, role=Role.OWNER, principal=Principal(user=user, session=None, api_key=None, ip=None)
    )
    now = datetime(2026, 12, 7, 12, 0)
    second: dict[str, Any] = {}

    def request_second() -> None:
        try:
            with platform.database.tenant_tx(org_id) as db:
                backtest = backtests.request_backtest(db, settings, access, families=["naive"], now=now)
                second["created"] = backtest.id
        except ConflictError as exc:
            second["error"] = exc.code

    def waiting_on_a_lock() -> bool:
        # pg_locks is visible to every role (pg_stat_activity hides other roles' wait events).
        row = owner_conn.execute("SELECT count(*) FROM pg_locks WHERE NOT granted").fetchone()
        return row is not None and row[0] > 0

    thread = threading.Thread(target=request_second)
    with platform.database.tenant_tx(org_id) as db:
        # The first request has checked and queued, but not yet committed, when the second one arrives.
        first_id = backtests.request_backtest(db, settings, access, families=["naive"], now=now).id
        thread.start()
        deadline = time.monotonic() + 10
        while thread.is_alive() and not waiting_on_a_lock() and time.monotonic() < deadline:
            time.sleep(0.02)
        # Without the lock the second request finished here, having passed both checks.
        assert thread.is_alive(), second
    thread.join(timeout=10)
    assert not thread.is_alive()
    assert second == {"error": "backtest_in_progress"}
    rows = (
        as_tenant(owner_conn, org_id)
        .execute("SELECT id FROM backtests WHERE org_id = %s", (org_id,))
        .fetchall()
    )
    assert rows == [(first_id,)]
