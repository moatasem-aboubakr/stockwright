"""The product journey through the HTTP API with the real database and the in-process worker: backtest
evidence, gated promotion, rollback, forecasts, order proposals with approval and export, and the weekly cycle
rolling back a champion whose live coverage breaks."""

from __future__ import annotations

import csv
import io
import uuid
from collections.abc import Callable
from datetime import timedelta
from typing import Any

import psycopg
import pytest
from platform_support import Account, error_code, outbox_messages, run_jobs
from product_support import (
    PANEL_START,
    PANEL_WEEKS,
    as_tenant,
    inventory_csv,
    load_panel,
    order_lines,
    promote,
    run_backtest,
    to_csv,
    trend_panel,
    upload_and_ingest,
)

from stockwright.app.config import Settings
from stockwright.app.context import Platform
from stockwright.app.models import Role
from stockwright.app.services import forecasting
from stockwright.ml.constants import LEVELS


def _supply(budget: float | None = None, **overrides: Any) -> dict[str, Any]:
    return {
        "review_period_weeks": 1,
        "service_level": 0.9,
        "holding_cost_rate": 0.25,
        "default_lead_time_mean_weeks": 2.0,
        "default_lead_time_cv": 0.3,
        "budget_cap": budget,
        "currency": "EUR",
        "rule_cover_weeks": 4,
        "rule_lookback_weeks": 8,
        **overrides,
    }


def test_backtest_promotion_forecast_orders_and_breach_rollback(
    platform: Platform,
    settings: Settings,
    make_account: Callable[..., Account],
    make_org: Callable[..., uuid.UUID],
    owner_conn: psycopg.Connection,
) -> None:
    owner, admin, analyst = make_account("owner"), make_account("admin"), make_account("analyst")
    org_id = make_org(owner, {Role.ADMIN: [admin], Role.ANALYST: [analyst]})
    as_tenant(owner_conn, org_id)
    panel = trend_panel()
    load_panel(platform, analyst, org_id, panel)
    skus = sorted(panel["sku"].unique())
    products = "sku,description,unit_cost,unit_price,moq,case_pack\n"
    products += 'SKU00,=HYPERLINK("http://evil"),1.00,2.00,50,1\nSKU01,Plain mug,1.50,3.00,1,12\n'
    upload_and_ingest(
        platform, analyst.browser, org_id, "products", products.encode(), filename="products.csv"
    )
    assert (
        admin.browser.client.put(
            f"/api/v1/orgs/{org_id}/settings/supply", json=_supply(), headers=admin.browser._headers(None)
        ).status_code
        == 200
    )

    # First backtest: the moving average (it lags the trend) against the seasonal-naive benchmark.
    first = run_backtest(platform, analyst, org_id, ["moving_average"])
    summary = first["summary"]
    assert summary["headline"]["best_model"] == "moving_average"
    assert summary["headline"]["benchmark"] == "seasonal_naive"
    assert summary["data"]["skus"] == 16
    assert len(summary["data"]["scored_origins"]) == 12
    assert summary["data"]["scored_origins"][-1] == str(PANEL_START + timedelta(weeks=PANEL_WEEKS - 1 - 8))
    # Selection window (4 origins) directly before the held-out evaluation window (12), after 2 warm-ups.
    data = summary["data"]
    assert data["evaluation_origins"] == data["scored_origins"]
    assert len(data["selection_origins"]) == 4
    assert data["origins"] == data["origins"][:2] + data["selection_origins"] + data["evaluation_origins"]
    assert data["selection_cutoff"] == data["evaluation_origins"][0]
    assert summary["protocol"]["selection_origins"] == 4
    assert summary["protocol"]["evaluation_origins"] == 12
    rows = {row["model"]: row for row in summary["families"]}
    assert rows["moving_average"]["selection_sql"] is not None
    assert rows["seasonal_naive"]["selection_sql"] is None  # benchmarks are not selected
    assert {row["model"]: row["role"] for row in summary["families"]} == {
        "moving_average": "candidate",
        "seasonal_naive": "benchmark",
        "naive": "benchmark",
    }
    skill = summary["headline"]["skill_vs_benchmark"]
    assert skill["estimate"] > 0
    assert skill["ci_low"] > 0
    coverage = summary["headline"]["coverage_80"]
    assert coverage["ci_low"] <= coverage["estimate"] <= coverage["ci_high"]
    assert "chronos2" in summary["unavailable"]
    decision = summary["decision"]
    assert decision["skus"] == 16
    assert decision["merchant_cover_weeks"] == 4
    assert len(decision["policy_frontier"]) == 6
    assert len(decision["rule_frontier"]) == 5
    assert decision["simulated"] is True
    assert decision["cost_source"] == {"simulated": 14, "product": 2}
    assert summary["per_class"]
    candidate_id = summary["candidate_model_version_id"]

    detail = analyst.browser.get(f"/api/v1/orgs/{org_id}/backtests/{first['id']}/skus/SKU03").json()
    assert {m["model"] for m in detail["metrics"]} == {"moving_average", "seasonal_naive", "naive"}
    assert len(detail["forecasts"]["moving_average"]) == 12 * 8
    assert set(detail["forecasts"]["moving_average"][0]["quantiles"]) == {
        "0.025",
        "0.1",
        "0.5",
        "0.9",
        "0.975",
    }
    assert detail["decision"]["policy_service_level"] == 0.9
    assert error_code(analyst.browser.get(f"/api/v1/orgs/{org_id}/backtests/{first['id']}/skus/NOPE")) == (
        "sku_not_found"
    )
    listed = analyst.browser.get(f"/api/v1/orgs/{org_id}/backtests").json()
    assert listed["items"][0]["headline"]["best_model"] == "moving_average"
    assert listed["items"][0]["summary"] is None

    # No forecast without a champion; analysts cannot promote.
    assert error_code(analyst.browser.post(f"/api/v1/orgs/{org_id}/forecasts")) == "no_champion"
    assert error_code(promote(analyst, org_id, candidate_id)) == "forbidden"
    # The read-only preview shows what the gate would decide; the admin's promote is the approval.
    preview = analyst.browser.get(f"/api/v1/orgs/{org_id}/models/{candidate_id}/gate-preview")
    assert preview.status_code == 200, preview.text
    preview_body = preview.json()
    assert preview_body["outcome"] == "promote"
    assert preview_body["would_promote"] is True
    assert preview_body["recorded"] is False
    assert preview_body["reference"] == "benchmark"
    assert preview_body["n_origins"] == 12
    assert owner.browser.get(f"/api/v1/orgs/{org_id}/gate-decisions").json()["total"] == 0
    promoted = promote(admin, org_id, candidate_id)
    assert promoted.status_code == 200, promoted.text
    gate = promoted.json()["decision"]
    assert gate["p_value"] == pytest.approx(preview_body["p_value"])
    assert gate["look"] == preview_body["look"]
    assert gate["outcome"] == "promote"
    assert gate["champion_id"] is None
    assert gate["look"] == 1
    assert gate["alpha_k"] == pytest.approx(0.025)
    assert gate["p_value"] <= gate["alpha_k"]
    assert gate["approved_by"] == str(admin.user_id)
    assert promoted.json()["model"]["stage"] == "champion"
    assert error_code(promote(admin, org_id, candidate_id)) == "invalid_stage"
    champion_ma = candidate_id

    # Second backtest: naive follows the trend better and replaces the champion through the gate.
    second = run_backtest(platform, analyst, org_id, ["naive"])
    assert second["summary"]["champion_model_version_id"] == champion_ma
    assert "champion" in {row["role"] for row in second["summary"]["families"]}
    naive_id = second["summary"]["candidate_model_version_id"]
    gate = promote(owner, org_id, naive_id).json()["decision"]
    assert gate["outcome"] == "promote"
    assert gate["champion_id"] == champion_ma
    models = {m["id"]: m for m in owner.browser.get(f"/api/v1/orgs/{org_id}/models").json()["items"]}
    assert models[naive_id]["stage"] == "champion"
    assert models[naive_id]["parent_id"] == champion_ma
    assert models[champion_ma]["stage"] == "archived"
    assert models[naive_id]["calibration_variant"] == "mondrian"
    assert len(models[naive_id]["artifact_digest"]) == 64

    # A worse challenger (moving average again) is kept out, and the same evidence is not re-tested.
    third = run_backtest(platform, analyst, org_id, ["moving_average"])
    challenger = third["summary"]["candidate_model_version_id"]
    refused = promote(admin, org_id, challenger).json()
    assert refused["decision"]["outcome"] == "keep"
    assert refused["decision"]["look"] == 1
    assert refused["decision"]["approved_by"] is None
    assert refused["model"]["stage"] == "rejected"
    assert error_code(promote(admin, org_id, challenger)) == "invalid_stage"
    decisions = owner.browser.get(f"/api/v1/orgs/{org_id}/gate-decisions").json()
    assert [d["outcome"] for d in decisions["items"]] == ["keep", "promote", "promote"]

    # A candidate evaluated against the naive champion...
    pending = run_backtest(platform, analyst, org_id, ["naive"])["summary"]["candidate_model_version_id"]

    # Manual rollback restores the moving average; rolling back again has nothing to restore.
    assert (
        error_code(analyst.browser.post(f"/api/v1/orgs/{org_id}/models/{naive_id}/rollback")) == "forbidden"
    )
    assert error_code(admin.browser.post(f"/api/v1/orgs/{org_id}/models/{champion_ma}/rollback")) == (
        "not_champion"
    )
    rolled = admin.browser.post(f"/api/v1/orgs/{org_id}/models/{naive_id}/rollback").json()
    assert rolled["restored"]["id"] == champion_ma
    assert rolled["rolled_back"]["stage"] == "rejected"
    assert error_code(admin.browser.post(f"/api/v1/orgs/{org_id}/models/{champion_ma}/rollback")) == (
        "no_previous_champion"
    )
    # ...is stale evidence once the moving average is champion again.
    stale = promote(admin, org_id, pending)
    assert stale.status_code == 409
    assert error_code(stale) == "stale_evidence"
    fourth = run_backtest(platform, analyst, org_id, ["naive"])
    naive_again = fourth["summary"]["candidate_model_version_id"]
    assert promote(admin, org_id, naive_again).json()["decision"]["outcome"] == "promote"

    # Forecast with the champion (naive again).
    job = analyst.browser.post(f"/api/v1/orgs/{org_id}/forecasts")
    assert job.status_code == 202, job.text
    run_jobs(platform)
    latest = analyst.browser.get(f"/api/v1/orgs/{org_id}/forecasts/latest", params={"limit": 5}).json()
    run_id = latest["run"]["id"]
    origin = PANEL_START + timedelta(weeks=PANEL_WEEKS - 1)
    assert latest["run"]["origin"] == str(origin)
    assert latest["run"]["model_version_id"] == naive_again
    assert latest["run"]["skus"] == 16
    assert latest["total"] == 16
    first_item = latest["items"][0]
    assert first_item["next_week"]["p10"] <= first_item["next_week"]["p50"] <= first_item["next_week"]["p90"]
    fan = analyst.browser.get(f"/api/v1/orgs/{org_id}/forecasts/{run_id}/skus/SKU05").json()
    assert [p["h"] for p in fan["forecast"]] == list(range(1, 9))
    assert list(fan["forecast"][0]["quantiles"]) == [f"{q:g}" for q in LEVELS]
    assert len(fan["history"]) == 52
    assert fan["actuals"] == []
    # The list's horizon total is the expected total: the sum of each week's quantile-estimated mean.
    weights = forecasting.mean_weights(LEVELS)
    expected = sum(
        sum(w * point["quantiles"][f"{q:g}"] for w, q in zip(weights, LEVELS, strict=True))
        for point in fan["forecast"]
    )
    listed = analyst.browser.get(f"/api/v1/orgs/{org_id}/forecasts/latest", params={"q": "SKU05"}).json()[
        "items"
    ]
    assert [item["sku"] for item in listed] == ["SKU05"]
    assert listed[0]["horizon_expected_total"] == pytest.approx(expected)
    stored = owner_conn.execute(
        "SELECT count(*), min(cardinality(quantiles)) FROM forecast_values WHERE run_id = %s", (run_id,)
    ).fetchone()
    assert stored == (16 * 8, len(LEVELS))

    # Proposals need stock; then MOQ, case packs and the budget shape the order.
    upload_and_ingest(platform, analyst.browser, org_id, "inventory", inventory_csv(skus, origin, 5))
    proposal = analyst.browser.post(f"/api/v1/orgs/{org_id}/order-proposals")
    assert proposal.status_code == 201, proposal.text
    body = proposal.json()
    lines = {line["sku"]: line for line in body["lines"]}
    assert len(lines) == 16
    assert lines["SKU00"]["quantity"] >= 50  # MOQ
    assert lines["SKU01"]["quantity"] % 12 == 0
    assert lines["SKU01"]["quantity"] > 0
    explanation = lines["SKU01"]["details"]
    assert explanation["inventory_position"] == 5
    assert explanation["rounding"]["case_pack"] == 12
    assert explanation["cost_source"] == "product"
    assert explanation["rule"]["cover_weeks"] == 4
    assert set(explanation["protection_demand"]) == {"0.5", "0.8", "0.95", "0.99"}
    assert explanation["order_up_to"] >= explanation["protection_demand"]["0.8"]
    assert body["totals"]["budget_binding"] is False
    unconstrained_cost = body["totals"]["order_cost"]

    assert (
        admin.browser.client.put(
            f"/api/v1/orgs/{org_id}/settings/supply",
            json=_supply(budget=round(unconstrained_cost / 3, 2)),
            headers=admin.browser._headers(None),
        ).status_code
        == 200
    )
    capped = analyst.browser.post(
        f"/api/v1/orgs/{org_id}/order-proposals", {"forecast_run_id": run_id}
    ).json()
    assert capped["totals"]["budget_binding"] is True
    assert capped["totals"]["order_cost"] <= unconstrained_cost / 3 + 1e-6
    assert any(line["details"]["rounding"]["budget_trimmed"] for line in capped["lines"])
    capped_lines = {line["sku"]: line for line in capped["lines"]}
    assert capped_lines["SKU01"]["quantity"] % 12 == 0
    assert capped_lines["SKU00"]["quantity"] in (0,) or capped_lines["SKU00"]["quantity"] >= 50

    # Approval: not by the creator (several members), not by an analyst; admins decide once.
    proposal_id = body["id"]
    assert error_code(
        analyst.browser.post(f"/api/v1/orgs/{org_id}/order-proposals/{proposal_id}/approve")
    ) == ("forbidden")
    assert error_code(
        analyst.browser.get(f"/api/v1/orgs/{org_id}/order-proposals/{proposal_id}/export.csv")
    ) == ("proposal_not_approved")
    admin_made = admin.browser.post(f"/api/v1/orgs/{org_id}/order-proposals").json()
    assert error_code(
        admin.browser.post(f"/api/v1/orgs/{org_id}/order-proposals/{admin_made['id']}/approve")
    ) == ("self_approval_forbidden")
    rejected = owner.browser.post(f"/api/v1/orgs/{org_id}/order-proposals/{admin_made['id']}/reject").json()
    assert rejected["status"] == "rejected"
    approved = admin.browser.post(f"/api/v1/orgs/{org_id}/order-proposals/{proposal_id}/approve").json()
    assert approved["status"] == "approved"
    assert approved["decided_by"] == str(admin.user_id)
    assert error_code(owner.browser.post(f"/api/v1/orgs/{org_id}/order-proposals/{proposal_id}/reject")) == (
        "proposal_not_draft"
    )

    export = analyst.browser.get(f"/api/v1/orgs/{org_id}/order-proposals/{proposal_id}/export.csv")
    assert export.status_code == 200
    assert export.headers["content-type"].startswith("text/csv")
    assert f"purchase-order-{proposal_id}.csv" in export.headers["content-disposition"]
    rows = list(csv.DictReader(io.StringIO(export.text)))
    by_sku = {row["sku"]: row for row in rows}
    assert by_sku["SKU00"]["description"] == '\'=HYPERLINK("http://evil")'
    assert by_sku["SKU01"]["currency"] == "EUR"
    assert int(by_sku["SKU01"]["quantity"]) == lines["SKU01"]["quantity"]
    assert all(float(row["quantity"]) > 0 for row in rows)
    listed = analyst.browser.get(
        f"/api/v1/orgs/{org_id}/order-proposals", params={"status": "approved"}
    ).json()
    assert [p["id"] for p in listed["items"]] == [proposal_id]
    actions = {
        row[0]
        for row in owner_conn.execute("SELECT action FROM audit_log WHERE org_id = %s", (org_id,)).fetchall()
    }
    assert {
        "upload.created",
        "supply_settings.updated",
        "backtest.requested",
        "model.promoted",
        "model.promotion_refused",
        "model.rolled_back",
        "order_proposal.approved",
        "order_proposal.rejected",
        "order_proposal.exported",
    } <= actions

    # Live demand jumps far above every interval: the weekly cycle scores the forecast, detects the
    # coverage breach, rolls back to the previous champion, forecasts again and drafts a proposal.
    after = trend_panel(weeks=PANEL_WEEKS + 4).query("week > @origin").assign(y=lambda f: f["y"] * 5)
    upload_and_ingest(
        platform,
        analyst.browser,
        org_id,
        "orders",
        to_csv(order_lines(after, tag="late")),
        filename="late.csv",
    )
    cycle = analyst.browser.post(f"/api/v1/orgs/{org_id}/cycles")
    assert cycle.status_code == 202, cycle.text
    assert run_jobs(platform) == 3  # the cycle, then the two rollback notices it queued (send_email)
    result = owner.browser.get(f"/api/v1/orgs/{org_id}/jobs/{cycle.json()['id']}").json()
    assert result["status"] == "succeeded", result
    outcome = result["result"]
    assert outcome["scored_points"] == 4
    assert outcome["monitoring"]["breach"] is True
    assert outcome["monitoring"]["rolled_back"] is True
    assert outcome["monitoring"]["restored_model_version_id"] == champion_ma
    assert outcome["monitoring"]["notified"] == 2  # owner and admin, queued as send_email jobs
    notices_queued = owner_conn.execute(
        "SELECT status, payload->>'template' FROM jobs WHERE org_id = %s AND kind = 'send_email'", (org_id,)
    ).fetchall()
    assert notices_queued == [("succeeded", "model_rolled_back")] * 2
    assert outcome["forecast"]["model_version_id"] == champion_ma
    assert "proposal_id" in outcome
    notices = outbox_messages(settings.email_outbox_dir, admin.email)
    assert any("rolled back" in str(m["Subject"]) for m in notices)

    monitoring = owner.browser.get(f"/api/v1/orgs/{org_id}/monitoring").json()
    assert monitoring["champion_id"] == champion_ma
    naive_series = next(s for s in monitoring["series"] if s["model_version_id"] == naive_again)
    assert len(naive_series["points"]) == 4
    assert naive_series["points"][-1]["breach"] is True
    assert all(p["coverage80"] < 0.5 for p in naive_series["points"])
    assert monitoring["breaches"][0]["model_version_id"] == naive_again
    assert {e["action"] for e in monitoring["events"]} >= {"model.rolled_back", "monitoring.breach"}
    automatic = next(e for e in monitoring["events"] if e["action"] == "model.rolled_back")
    assert automatic["reason"] == "coverage_breach"
    assert automatic["model_version_id"] == naive_again
    assert automatic["restored_model_version_id"] == champion_ma
    assert monitoring["rule"]["window_weeks"] == 4
    draft = owner.browser.get(f"/api/v1/orgs/{org_id}/order-proposals/{outcome['proposal_id']}").json()
    assert draft["status"] == "draft"
    assert draft["created_by"] is None
    # A system-drafted proposal can be approved by any admin.
    assert (
        admin.browser.post(f"/api/v1/orgs/{org_id}/order-proposals/{draft['id']}/approve").status_code == 200
    )

    # Re-running the cycle finds nothing new to score and does not roll back again.
    analyst.browser.post(f"/api/v1/orgs/{org_id}/cycles")
    run_jobs(platform)
    again = owner.browser.get(f"/api/v1/orgs/{org_id}/models").json()["items"]
    assert next(m for m in again if m["id"] == champion_ma)["stage"] == "champion"


def test_single_member_org_may_approve_its_own_proposal_and_backtest_guards(
    platform: Platform,
    make_account: Callable[..., Account],
    make_org: Callable[..., uuid.UUID],
    owner_conn: psycopg.Connection,
) -> None:
    owner = make_account("solo")
    org_id = make_org(owner)
    short = owner.browser.post(f"/api/v1/orgs/{org_id}/backtests", {"families": ["naive"]})
    assert error_code(short) == "insufficient_history"
    load_panel(platform, owner, org_id, trend_panel(n_skus=4))
    assert error_code(owner.browser.post(f"/api/v1/orgs/{org_id}/order-proposals")) == "no_forecast"
    assert error_code(owner.browser.post(f"/api/v1/orgs/{org_id}/backtests", {"families": ["ets"]})) == (
        "unknown_family"
    )
    queued = owner.browser.post(f"/api/v1/orgs/{org_id}/backtests", {"families": ["naive"]})
    assert queued.status_code == 202
    assert error_code(owner.browser.post(f"/api/v1/orgs/{org_id}/backtests")) == "backtest_in_progress"
    run_jobs(platform)
    backtest = owner.browser.get(f"/api/v1/orgs/{org_id}/backtests/{queued.json()['id']}").json()
    assert backtest["status"] == "succeeded"
    candidate = backtest["summary"]["candidate_model_version_id"]
    assert promote(owner, org_id, candidate).json()["decision"]["outcome"] == "promote"
    owner.browser.post(f"/api/v1/orgs/{org_id}/forecasts")
    run_jobs(platform)
    origin = PANEL_START + timedelta(weeks=PANEL_WEEKS - 1)
    upload_and_ingest(
        platform, owner.browser, org_id, "inventory", inventory_csv(["SKU00", "SKU01"], origin, 0)
    )
    proposal = owner.browser.post(f"/api/v1/orgs/{org_id}/order-proposals").json()
    assert proposal["totals"]["skipped_by_reason"] == {"no_inventory_snapshot": 2}
    assert len(proposal["lines"]) == 2
    approved = owner.browser.post(f"/api/v1/orgs/{org_id}/order-proposals/{proposal['id']}/approve")
    assert approved.status_code == 200
    assert approved.json()["status"] == "approved"

    # Backtests per month are a plan entitlement (free: 10).
    owner_conn.execute(
        "UPDATE usage SET value = 10 WHERE org_id = %s AND metric = 'backtest_runs'", (org_id,)
    )
    limited = owner.browser.post(f"/api/v1/orgs/{org_id}/backtests", {"families": ["naive"]})
    assert error_code(limited) == "plan_limit_exceeded"
    assert limited.json()["error"]["details"]["entitlement"] == "backtests_per_month"


def test_corrupt_champion_artifact_fails_the_forecast_and_keeps_the_champion(
    platform: Platform,
    settings: Settings,
    make_account: Callable[..., Account],
    make_org: Callable[..., uuid.UUID],
    caplog: pytest.LogCaptureFixture,
) -> None:
    owner = make_account("owner")
    org_id = make_org(owner)
    load_panel(platform, owner, org_id, trend_panel(n_skus=4))
    backtest = run_backtest(platform, owner, org_id, ["naive"])
    candidate = backtest["summary"]["candidate_model_version_id"]
    assert promote(owner, org_id, candidate).json()["decision"]["outcome"] == "promote"
    digest = next(
        m["artifact_digest"] for m in owner.browser.get(f"/api/v1/orgs/{org_id}/models").json()["items"]
    )
    model_file = settings.artifact_dir / "orgs" / str(org_id) / "models" / "sha256" / digest / "content"
    (model_file / "model.json").write_text('{"tampered": true}')
    job = owner.browser.post(f"/api/v1/orgs/{org_id}/forecasts").json()
    run_jobs(platform)
    failed = owner.browser.get(f"/api/v1/orgs/{org_id}/jobs/{job['id']}").json()
    assert failed["status"] == "failed"
    assert "verification" in failed["error"]
    models = owner.browser.get(f"/api/v1/orgs/{org_id}/models").json()["items"]
    assert models[0]["stage"] == "champion"
    events = owner.browser.get(f"/api/v1/orgs/{org_id}/monitoring").json()["events"]
    assert events[0]["action"] == "model.artifact_corrupt"
    assert (
        error_code(owner.browser.get(f"/api/v1/orgs/{org_id}/forecasts/latest")) == "forecast_run_not_found"
    )
    # The stable warning the OBSERVABILITY alert matches (the job error names no exception class).
    warnings = [r for r in caplog.records if r.getMessage() == forecasting.ARTIFACT_FAILED_MESSAGE]
    assert len(warnings) == 1
    assert warnings[0].levelname == "WARNING"
