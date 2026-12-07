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
from stockwright.app.services import uploads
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
