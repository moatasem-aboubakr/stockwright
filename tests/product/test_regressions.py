"""Regression tests for defects found in review: self-approval rules that deadlocked proposals, ingest and
demand rebuilds racing with a concurrent ingest, rejected uploads that could never be re-ingested, a corrupt
backtest artifact surfacing as a server error, and exports showing current instead of applied MOQs."""

from __future__ import annotations

import csv
import io
import uuid
from collections.abc import Callable
from datetime import timedelta
from pathlib import Path
from typing import Any
from urllib.parse import quote

import pandas as pd
import psycopg
import pytest
from platform_support import Account, error_code, run_jobs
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
    upload,
    upload_and_ingest,
)

from stockwright.app.config import Settings
from stockwright.app.context import Platform
from stockwright.app.models import Role
from stockwright.app.security.rate_limit import bucket_key
from stockwright.app.services import orders, uploads
from stockwright.ml.data.contracts import IngestReference


def _proposal_ready(platform: Platform, owner: Account, org_id: uuid.UUID) -> dict[str, Any]:
    """Champion, forecast, empty shelves and a draft proposal created by ``owner``."""
    panel = trend_panel(n_skus=4)
    load_panel(platform, owner, org_id, panel)
    backtest = run_backtest(platform, owner, org_id, ["naive"])
    candidate = backtest["summary"]["candidate_model_version_id"]
    assert promote(owner, org_id, candidate).json()["decision"]["outcome"] == "promote"
    assert owner.browser.post(f"/api/v1/orgs/{org_id}/forecasts").status_code == 202
    run_jobs(platform)
    origin = PANEL_START + timedelta(weeks=PANEL_WEEKS - 1)
    skus = sorted(panel["sku"].unique())
    upload_and_ingest(platform, owner.browser, org_id, "inventory", inventory_csv(skus, origin, 0))
    proposal = owner.browser.post(f"/api/v1/orgs/{org_id}/order-proposals")
    assert proposal.status_code == 201, proposal.text
    body: dict[str, Any] = proposal.json()
    return body


def test_only_admin_may_decide_own_proposal_when_other_members_cannot(
    platform: Platform, make_account: Callable[..., Account], make_org: Callable[..., uuid.UUID]
) -> None:
    owner, analyst, viewer = make_account("owner"), make_account("analyst"), make_account("viewer")
    org_id = make_org(owner, {Role.ANALYST: [analyst], Role.VIEWER: [viewer]})
    proposal = _proposal_ready(platform, owner, org_id)
    # Nobody else may approve (the analyst and viewer lack the role), so the owner's own approval is allowed.
    assert error_code(
        analyst.browser.post(f"/api/v1/orgs/{org_id}/order-proposals/{proposal['id']}/approve")
    ) == ("forbidden")
    approved = owner.browser.post(f"/api/v1/orgs/{org_id}/order-proposals/{proposal['id']}/approve")
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "approved"


def test_export_shows_the_moq_and_case_pack_the_quantities_were_rounded_to(
    platform: Platform, make_account: Callable[..., Account], make_org: Callable[..., uuid.UUID]
) -> None:
    owner = make_account("owner")
    org_id = make_org(owner)
    proposal = _proposal_ready(platform, owner, org_id)
    ordered = {line["sku"]: line for line in proposal["lines"] if line["quantity"] > 0}
    assert ordered
    sku = sorted(ordered)[0]
    applied = ordered[sku]["details"]["rounding"]
    assert (
        owner.browser.post(f"/api/v1/orgs/{org_id}/order-proposals/{proposal['id']}/approve").status_code
        == 200
    )
    changed = owner.browser.patch(f"/api/v1/orgs/{org_id}/products/{sku}", {"moq": 977, "case_pack": 13})
    assert changed.status_code == 200, changed.text
    export = owner.browser.get(f"/api/v1/orgs/{org_id}/order-proposals/{proposal['id']}/export.csv")
    assert export.status_code == 200
    row = next(r for r in csv.DictReader(io.StringIO(export.text)) if r["sku"] == sku)
    assert (int(row["moq"]), int(row["case_pack"])) == (applied["moq"], applied["case_pack"])
    assert int(row["quantity"]) == int(ordered[sku]["quantity"])


def test_order_ingest_rechecks_duplicates_stored_by_a_concurrent_ingest(
    platform: Platform,
    make_account: Callable[..., Account],
    make_org: Callable[..., uuid.UUID],
    owner_conn: psycopg.Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner = make_account("owner")
    org_id = make_org(owner)
    lines = order_lines(trend_panel(n_skus=3, weeks=20))
    assert len(lines) == 60
    first, overlap = lines.iloc[:40], lines.iloc[20:]  # 20 lines in common
    with platform.database.tenant_tx(org_id) as db:
        stale = uploads.ingest_reference(db, org_id)  # what a job reading before the first commit saw
    assert upload_and_ingest(platform, owner.browser, org_id, "orders", to_csv(first))["status"] == "accepted"

    real = uploads.ingest_reference
    calls: list[int] = []

    def stale_then_real(db: Any, org: uuid.UUID, **restrict: Any) -> IngestReference:
        calls.append(1)
        return stale if len(calls) == 1 else real(db, org, **restrict)

    monkeypatch.setattr(uploads, "ingest_reference", stale_then_real)
    second = upload_and_ingest(platform, owner.browser, org_id, "orders", to_csv(overlap), filename="b.csv")
    assert second["status"] == "accepted"
    assert len(calls) == 2  # the stale validation was detected at write time and repeated
    assert second["report"]["quarantine_reasons"] == {"duplicate_line": 20}
    stored = as_tenant(owner_conn, org_id).execute(
        "SELECT count(*), count(DISTINCT order_id) FROM order_lines WHERE org_id = %s", (org_id,)
    )
    assert stored.fetchone() == (len(lines), len(lines))


def test_demand_rebuild_does_not_overwrite_lines_committed_while_it_computed(
    platform: Platform,
    make_account: Callable[..., Account],
    make_org: Callable[..., uuid.UUID],
    owner_conn: psycopg.Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    owner = make_account("owner")
    org_id = make_org(owner)
    panel = trend_panel(n_skus=2, weeks=10)
    loaded = load_panel(platform, owner, org_id, panel)
    conn = as_tenant(owner_conn, org_id)
    week = PANEL_START + timedelta(weeks=3)
    before = conn.execute(
        "SELECT quantity FROM demand_weekly WHERE org_id = %s AND sku = 'SKU00' AND week = %s", (org_id, week)
    ).fetchone()
    assert before is not None

    real = uploads.to_weekly
    inserted: list[bool] = []

    def concurrent_commit(*args: Any, **kwargs: Any) -> pd.DataFrame:
        if not inserted:  # another ingest commits a line after this rebuild read the order lines
            conn.execute(
                "INSERT INTO order_lines (org_id, upload_id, order_id, sku, ordered_at, quantity, "
                "unit_price) VALUES (%s, %s, 'late-1', 'SKU00', %s, 1000, 2.0)",
                (org_id, loaded["id"], f"{week + timedelta(days=2)}T12:00:00+00:00"),
            )
            inserted.append(True)
        return real(*args, **kwargs)

    monkeypatch.setattr(uploads, "to_weekly", concurrent_commit)
    uploads.rebuild_demand(
        platform.database, org_id, now=pd.Timestamp("2026-12-07", tz="UTC").to_pydatetime()
    )
    after = conn.execute(
        "SELECT quantity FROM demand_weekly WHERE org_id = %s AND sku = 'SKU00' AND week = %s", (org_id, week)
    ).fetchone()
    assert after == (before[0] + 1000,)


def test_rejected_upload_is_ingested_again_when_sent_again(
    platform: Platform,
    make_account: Callable[..., Account],
    make_org: Callable[..., uuid.UUID],
    owner_conn: psycopg.Connection,
) -> None:
    owner = make_account("owner")
    org_id = make_org(owner)
    data = ("sku\n" + "".join(f"P{k:04d}\n" for k in range(501))).encode()
    first = upload_and_ingest(platform, owner.browser, org_id, "products", data, filename="p.csv")
    assert first["status"] == "rejected"
    assert first["report"]["errors"][0]["code"] == "plan_limit_exceeded"

    owner_conn.execute("UPDATE organizations SET plan = 'team' WHERE id = %s", (org_id,))  # the upgrade
    again = upload(owner.browser, org_id, "products", data, "p.csv")
    assert again.status_code == 200
    assert again.json()["id"] == first["id"]
    assert again.json()["status"] == "pending"
    assert again.json()["job_id"] not in (None, first["job_id"])
    assert run_jobs(platform) == 1
    detail = owner.browser.get(f"/api/v1/orgs/{org_id}/uploads/{first['id']}").json()
    assert detail["status"] == "accepted"
    assert detail["rows_accepted"] == 501
    assert detail["job_id"] == again.json()["job_id"]
    assert as_tenant(owner_conn, org_id).execute(
        "SELECT count(*) FROM products WHERE org_id = %s", (org_id,)
    ).fetchone() == (501,)
    actions = [
        row[0]
        for row in owner_conn.execute(
            "SELECT action FROM audit_log WHERE org_id = %s AND target_id = %s ORDER BY id",
            (org_id, first["id"]),
        )
    ]
    assert actions == ["upload.created", "upload.reprocessed"]
    # An accepted upload stays idempotent: sending it once more queues nothing.
    assert upload(owner.browser, org_id, "products", data, "p.csv").status_code == 200
    assert run_jobs(platform) == 0


def test_corrupt_backtest_detail_is_a_conflict_not_a_server_error(
    platform: Platform,
    settings: Settings,
    make_account: Callable[..., Account],
    make_org: Callable[..., uuid.UUID],
) -> None:
    owner = make_account("owner")
    org_id = make_org(owner)
    load_panel(platform, owner, org_id, trend_panel(n_skus=4))
    backtest = run_backtest(platform, owner, org_id, ["naive"])
    detail_url = f"/api/v1/orgs/{org_id}/backtests/{backtest['id']}/skus/SKU00"
    assert owner.browser.get(detail_url).status_code == 200
    store = settings.artifact_dir / "orgs" / str(org_id) / "backtests" / "sha256"
    metrics: Path = next(store.glob("*/content/sku_metrics.parquet"))
    metrics.write_bytes(b"PAR1 tampered PAR1")
    response = owner.browser.get(detail_url)
    assert response.status_code == 409
    assert error_code(response) == "artifact_corrupt"


def test_skus_containing_a_slash_are_addressable(
    platform: Platform, make_account: Callable[..., Account], make_org: Callable[..., uuid.UUID]
) -> None:
    owner = make_account("owner")
    org_id = make_org(owner)
    products = b"sku,description\nAB/12,Mug with a slashed code\n"
    assert upload_and_ingest(platform, owner.browser, org_id, "products", products)["status"] == "accepted"
    encoded = quote("AB/12", safe="")
    detail = owner.browser.get(f"/api/v1/orgs/{org_id}/catalog/{encoded}")
    assert detail.status_code == 200, detail.text
    assert detail.json()["sku"] == "AB/12"
    patched = owner.browser.patch(f"/api/v1/orgs/{org_id}/products/{encoded}", {"moq": 6})
    assert patched.status_code == 200, patched.text
    assert patched.json()["moq"] == 6


def test_huge_order_lines_are_quarantined_and_cannot_break_the_demand_rebuild(
    platform: Platform,
    make_account: Callable[..., Account],
    make_org: Callable[..., uuid.UUID],
    owner_conn: psycopg.Connection,
) -> None:
    """Two accepted 1e308 lines in one SKU-week overflowed ``sum(quantity)`` in every later demand rebuild and
    weekly cycle of the organisation (order lines are never deleted)."""
    owner = make_account("owner")
    org_id = make_org(owner)
    body = (
        b"order_id,sku,ordered_at,quantity,unit_price\n"
        b"A1,MUG,2025-06-02T10:00:00,1e308,2.5\n"
        b"A2,MUG,2025-06-03T10:00:00,1e308,2.5\n"
        b"A3,MUG,2025-06-03T11:00:00,2,1e308\n"
        b"A4,MUG,2025-06-10T10:00:00,3,2.5\n"
    )
    result = upload_and_ingest(platform, owner.browser, org_id, "orders", body)
    assert result["status"] == "accepted"
    assert result["rows_accepted"] == 1
    assert result["report"]["quarantine_reasons"] == {"bad_number": 3}
    jobs = owner_conn.execute(
        "SELECT status, error FROM jobs WHERE org_id = %s AND kind = 'rebuild_demand'", (org_id,)
    ).fetchall()
    assert jobs == [("succeeded", None)]
    as_tenant(owner_conn, org_id)
    assert owner_conn.execute(
        "SELECT week, quantity FROM demand_weekly WHERE org_id = %s AND quantity > 0", (org_id,)
    ).fetchall() == [(pd.Timestamp("2025-06-09").date(), 3.0)]

    # The table enforces the same bound, whatever path writes to it.
    for quantity, price in ((1e308, 2.5), (0.0, 2.5), (3.0, 1e308)):
        with pytest.raises(psycopg.errors.CheckViolation), owner_conn.transaction():
            owner_conn.execute(
                "INSERT INTO order_lines (org_id, upload_id, order_id, sku, ordered_at, quantity, "
                "unit_price) VALUES (%s, %s, 'X', 'MUG', '2025-06-03T10:00:00Z', %s, %s)",
                (org_id, result["id"], quantity, price),
            )


def test_rolled_back_models_forecast_cannot_back_new_or_approved_proposals(
    platform: Platform, make_account: Callable[..., Account], make_org: Callable[..., uuid.UUID]
) -> None:
    owner = make_account("owner")
    org_id = make_org(owner)
    b = owner.browser
    panel = trend_panel()
    load_panel(platform, owner, org_id, panel)
    ma = run_backtest(platform, owner, org_id, ["moving_average"])["summary"]["candidate_model_version_id"]
    assert promote(owner, org_id, ma).json()["decision"]["outcome"] == "promote"
    naive = run_backtest(platform, owner, org_id, ["naive"])["summary"]["candidate_model_version_id"]
    assert promote(owner, org_id, naive).json()["decision"]["outcome"] == "promote"
    assert b.post(f"/api/v1/orgs/{org_id}/forecasts").status_code == 202
    run_jobs(platform)
    run_id = b.get(f"/api/v1/orgs/{org_id}/forecasts/latest").json()["run"]["id"]
    origin = PANEL_START + timedelta(weeks=PANEL_WEEKS - 1)
    skus = sorted(panel["sku"].unique())
    upload_and_ingest(platform, b, org_id, "inventory", inventory_csv(skus, origin, 0))
    draft = b.post(f"/api/v1/orgs/{org_id}/order-proposals")
    assert draft.status_code == 201, draft.text
    assert draft.json()["totals"]["model_version_id"] == naive

    rolled = b.post(f"/api/v1/orgs/{org_id}/models/{naive}/rollback")
    assert rolled.status_code == 200, rolled.text
    assert rolled.json()["rolled_back"]["stage"] == "rejected"

    # Neither the latest run nor an explicitly chosen one from the rolled-back model may back new orders...
    stale = b.post(f"/api/v1/orgs/{org_id}/order-proposals")
    assert stale.status_code == 409, stale.text
    assert error_code(stale) == "stale_forecast"
    assert error_code(b.post(f"/api/v1/orgs/{org_id}/order-proposals", {"forecast_run_id": run_id})) == (
        "stale_forecast"
    )
    # ...nor can a draft built from it before the rollback be approved; it can still be rejected.
    pending = f"/api/v1/orgs/{org_id}/order-proposals/{draft.json()['id']}"
    assert error_code(b.post(f"{pending}/approve")) == "stale_forecast"
    assert b.get(pending).json()["status"] == "draft"
    assert b.post(f"{pending}/reject").json()["status"] == "rejected"

    # A new forecast with the restored champion unblocks proposals.
    assert b.post(f"/api/v1/orgs/{org_id}/forecasts").status_code == 202
    run_jobs(platform)
    fresh = b.post(f"/api/v1/orgs/{org_id}/order-proposals")
    assert fresh.status_code == 201, fresh.text
    assert fresh.json()["totals"]["model_version_id"] == ma


def test_export_leaves_simulated_costs_blank_and_labels_the_cost_source(
    platform: Platform, make_account: Callable[..., Account], make_org: Callable[..., uuid.UUID]
) -> None:
    """Without a product unit cost the proposal simulates one (0.6 x recent price); the purchase-order CSV
    printed it as a real price, unlabelled and with float noise (``1.7999999999999998``)."""
    owner = make_account("owner")
    org_id = make_org(owner)
    panel = trend_panel(n_skus=4)
    load_panel(platform, owner, org_id, panel)
    candidate = run_backtest(platform, owner, org_id, ["naive"])["summary"]["candidate_model_version_id"]
    assert promote(owner, org_id, candidate).json()["decision"]["outcome"] == "promote"
    assert owner.browser.post(f"/api/v1/orgs/{org_id}/forecasts").status_code == 202
    run_jobs(platform)
    origin = PANEL_START + timedelta(weeks=PANEL_WEEKS - 1)
    skus = sorted(panel["sku"].unique())
    upload_and_ingest(platform, owner.browser, org_id, "inventory", inventory_csv(skus, origin, 0))
    priced = skus[0]
    patched = owner.browser.patch(f"/api/v1/orgs/{org_id}/products/{priced}", {"unit_cost": 1.15})
    assert patched.status_code == 200, patched.text
    created = owner.browser.post(f"/api/v1/orgs/{org_id}/order-proposals")
    assert created.status_code == 201, created.text
    proposal = created.json()
    sources = {
        line["sku"]: line["details"]["cost_source"] for line in proposal["lines"] if line["quantity"] > 0
    }
    assert sources.get(priced) == "product"
    assert "simulated" in sources.values()
    assert proposal["totals"]["simulated_costs"] is True
    approved = owner.browser.post(f"/api/v1/orgs/{org_id}/order-proposals/{proposal['id']}/approve")
    assert approved.status_code == 200, approved.text
    export = owner.browser.get(f"/api/v1/orgs/{org_id}/order-proposals/{proposal['id']}/export.csv")
    assert export.status_code == 200
    rows = {row["sku"]: row for row in csv.DictReader(io.StringIO(export.text))}
    assert set(rows) == set(sources)
    for sku, source in sources.items():
        row = rows[sku]
        assert row["cost_source"] == source
        if source == "simulated":
            assert (row["unit_cost"], row["line_cost"]) == ("", ""), row
    real = rows[priced]
    assert real["unit_cost"] == "1.15"
    assert real["line_cost"] == str(round(int(real["quantity"]) * 1.15, 2))


def test_pages_past_the_last_item_still_report_the_true_total(
    platform: Platform, make_account: Callable[..., Account], make_org: Callable[..., uuid.UUID]
) -> None:
    """The catalog and the forecast summary read ``total`` from a window count on the page's rows, so a page
    past the last item reported total 0 and stranded the web pager on "0 of 0"."""
    owner = make_account("owner")
    org_id = make_org(owner)
    load_panel(platform, owner, org_id, trend_panel(n_skus=4))
    backtest = run_backtest(platform, owner, org_id, ["naive"])
    assert promote(owner, org_id, backtest["summary"]["candidate_model_version_id"]).status_code == 200
    assert owner.browser.post(f"/api/v1/orgs/{org_id}/forecasts").status_code == 202
    run_jobs(platform)
    for path in ("catalog", "forecasts/latest"):
        base = f"/api/v1/orgs/{org_id}/{path}"
        first = owner.browser.get(f"{base}?limit=2").json()
        past = owner.browser.get(f"{base}?offset=10&limit=2").json()
        assert (first["total"], len(first["items"])) == (4, 2), path
        assert (past["items"], past["total"], past["offset"]) == ([], 4, 10), path
        filtered = owner.browser.get(f"{base}?q=no-such-sku&offset=10&limit=2").json()
        assert (filtered["items"], filtered["total"]) == ([], 0), path


def test_moq_or_case_pack_too_large_for_the_column_is_quarantined_not_a_stuck_upload(
    platform: Platform,
    make_account: Callable[..., Account],
    make_org: Callable[..., uuid.UUID],
    owner_conn: psycopg.Connection,
) -> None:
    """Validation set no upper bound on moq/case_pack, so 3e9 passed it and overflowed the int4 column on
    every ingest attempt, leaving the upload in 'processing' for good."""
    owner = make_account("owner")
    org_id = make_org(owner)
    data = b"sku,moq,case_pack\nBIG1,3000000000,6\nBIG2,2,3000000000\nOK1,1000000,1000000\n"
    detail = upload_and_ingest(platform, owner.browser, org_id, "products", data, filename="p.csv")
    assert detail["status"] == "accepted", detail
    assert (detail["rows_accepted"], detail["rows_quarantined"]) == (1, 2)
    assert detail["report"]["quarantine_reasons"] == {"bad_number": 2}
    assert as_tenant(owner_conn, org_id).execute(
        "SELECT sku, moq, case_pack FROM products WHERE org_id = %s", (org_id,)
    ).fetchall() == [("OK1", 1_000_000, 1_000_000)]


def test_upload_whose_ingest_job_failed_for_good_is_ingested_again_when_sent_again(
    platform: Platform,
    make_account: Callable[..., Account],
    make_org: Callable[..., uuid.UUID],
    owner_conn: psycopg.Connection,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A terminal ingest failure left the upload in 'processing' and a re-upload returned that row without
    queueing anything, so the merchant could never retry."""
    owner = make_account("owner")
    org_id = make_org(owner)
    data = b"sku,moq\nSKU1,4\n"

    def broken(*args: Any, **kwargs: Any) -> None:
        raise RuntimeError("database unavailable")

    with monkeypatch.context() as patch:
        patch.setattr(uploads, "_write_result", broken)
        first = upload(owner.browser, org_id, "products", data, "p.csv")
        assert first.status_code == 201, first.text
        for _ in range(3):  # every retry fails; skip the backoff
            owner_conn.execute("UPDATE jobs SET run_after = now() WHERE status = 'queued'")
            run_jobs(platform)
    upload_id = first.json()["id"]
    assert owner_conn.execute(
        "SELECT status FROM jobs WHERE org_id = %s AND idempotency_key = %s", (org_id, f"ingest:{upload_id}")
    ).fetchone() == ("failed",)
    stuck = owner.browser.get(f"/api/v1/orgs/{org_id}/uploads/{upload_id}").json()
    assert stuck["status"] == "processing"

    again = upload(owner.browser, org_id, "products", data, "p.csv")
    assert again.status_code == 200, again.text
    assert again.json()["id"] == upload_id
    assert again.json()["status"] == "pending"
    assert run_jobs(platform) == 1
    detail = owner.browser.get(f"/api/v1/orgs/{org_id}/uploads/{upload_id}").json()
    assert (detail["status"], detail["rows_accepted"]) == ("accepted", 1)
    # While an ingest job is still queued, a re-upload does not queue a second one.
    pending = upload(owner.browser, org_id, "products", b"sku\nSKU2\n", "q.csv")
    assert (
        upload(owner.browser, org_id, "products", b"sku\nSKU2\n", "q.csv").json()["id"]
        == pending.json()["id"]
    )
    assert run_jobs(platform) == 1


def test_product_deactivated_after_the_forecast_is_not_ordered(
    platform: Platform, make_account: Callable[..., Account], make_org: Callable[..., uuid.UUID]
) -> None:
    """The proposal took its SKUs from the stored forecast run and never checked the active flag, so a product
    deactivated after the forecast (with a stored price) still got an order line that could be approved and
    exported as a purchase order."""
    owner = make_account("owner")
    org_id = make_org(owner)
    first = _proposal_ready(platform, owner, org_id)
    sku = next(line["sku"] for line in first["lines"] if line["quantity"] > 0)
    changed = owner.browser.patch(
        f"/api/v1/orgs/{org_id}/products/{quote(sku, safe='')}",
        {"active": False, "unit_cost": 2.0, "unit_price": 5.0},
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["active"] is False

    second = owner.browser.post(f"/api/v1/orgs/{org_id}/order-proposals")
    assert second.status_code == 201, second.text
    body = second.json()
    assert sku not in {line["sku"] for line in body["lines"]}
    assert body["totals"]["skipped"][sku] == "inactive"
    assert body["totals"]["skipped_by_reason"]["inactive"] == 1
    assert any(line["quantity"] > 0 for line in body["lines"])  # the other products are still ordered


def test_member_proposals_draw_from_a_per_organisation_rate_limit(
    platform: Platform,
    make_account: Callable[..., Account],
    make_org: Callable[..., uuid.UUID],
    owner_conn: psycopg.Connection,
) -> None:
    """SEC-08: proposals are computed inside the request, so each organisation has a budget for them."""
    owner = make_account("owner")
    org_id = make_org(owner)
    _proposal_ready(platform, owner, org_id)  # draws one token
    owner_conn.execute(
        "INSERT INTO rate_limits (key, tokens, updated_at) VALUES (%s, 0, clock_timestamp()) "
        "ON CONFLICT (key) DO UPDATE SET tokens = 0, updated_at = clock_timestamp()",
        (bucket_key(orders.PROPOSAL_BUCKET, str(org_id)),),
    )
    limited = owner.browser.post(f"/api/v1/orgs/{org_id}/order-proposals")
    assert limited.status_code == 429
    assert error_code(limited) == "rate_limited"
    assert int(limited.headers["Retry-After"]) > 0
    drafts = (
        as_tenant(owner_conn, org_id)
        .execute("SELECT count(*) FROM order_proposals WHERE org_id = %s", (org_id,))
        .fetchone()
    )
    assert drafts == (1,)  # the refused request computed and stored nothing
