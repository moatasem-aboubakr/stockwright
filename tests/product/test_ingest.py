"""Uploads and API ingest end to end: validation, quarantine, idempotency, limits, entitlements, demand
rebuild and the catalogue."""

from __future__ import annotations

import hashlib
import uuid
from collections.abc import Callable
from datetime import date

import psycopg
from platform_support import Account, Browser, error_code, run_jobs
from product_support import (
    MAX_DECOMPRESSED_BYTES,
    MAX_UPLOAD_BYTES,
    as_tenant,
    bearer,
    create_key,
    gz,
    inventory_csv,
    order_lines,
    to_csv,
    trend_panel,
    upload,
    upload_and_ingest,
)

from stockwright.app.config import Settings
from stockwright.app.context import Platform
from stockwright.app.models import Role
from stockwright.app.security.rate_limit import bucket_key
from stockwright.app.services.panel import load_demand
from stockwright.ml.data.classify import classify

ORDER_HEADER = "order_id,sku,ordered_at,quantity,unit_price,customer_id\n"


def test_upload_ingest_rebuild_and_catalogue(
    platform: Platform,
    make_account: Callable[..., Account],
    make_org: Callable[..., uuid.UUID],
    owner_conn: psycopg.Connection,
) -> None:
    owner = make_account("owner")
    org_id = make_org(owner)
    as_tenant(owner_conn, org_id)
    panel = trend_panel(n_skus=6, weeks=30)
    lines = order_lines(panel, customer=True)
    response = upload(owner.browser, org_id, "orders", gz(to_csv(lines)), "history.csv.gz")
    assert response.status_code == 201, response.text
    created = response.json()
    assert created["status"] == "pending"
    assert created["job_id"] is not None
    assert created["filename"] == "history.csv.gz"
    assert run_jobs(platform) == 2  # ingest_upload, then rebuild_demand

    upload_row = owner.browser.get(f"/api/v1/orgs/{org_id}/uploads/{created['id']}").json()
    assert upload_row["status"] == "accepted"
    assert upload_row["rows_total"] == len(lines)
    assert upload_row["rows_accepted"] == len(lines)
    assert upload_row["report"]["skus_created"] == 6
    stored = owner_conn.execute(
        "SELECT count(*), count(DISTINCT customer_ref), bool_or(customer_ref LIKE 'C0%%') FROM order_lines "
        "WHERE org_id = %s",
        (org_id,),
    ).fetchone()
    assert stored == (len(lines), 7, False)  # seven customers, hashed, never stored raw

    weekly = owner_conn.execute(
        "SELECT count(*), sum(quantity), min(week), max(week) FROM demand_weekly WHERE org_id = %s", (org_id,)
    ).fetchone()
    assert weekly is not None
    assert weekly[0] == len(panel)
    assert weekly[1] == panel.loc[panel["y"] > 0, "y"].sum()
    assert (weekly[2], weekly[3]) == (panel["week"].min(), panel["week"].max())

    catalog = owner.browser.get(
        f"/api/v1/orgs/{org_id}/catalog", params={"sort": "-total", "limit": 4}
    ).json()
    assert catalog["total"] == 6
    assert len(catalog["items"]) == 4
    totals = [item["total_units"] for item in catalog["items"]]
    assert totals == sorted(totals, reverse=True)
    item = catalog["items"][0]
    assert item["weeks"] == 30
    assert "no_inventory_snapshot" in item["quality_flags"]
    assert "missing_unit_cost" in item["quality_flags"]

    with platform.database.tenant_tx(org_id) as db:
        demand = load_demand(db, org_id)
    expected = classify(demand, demand["week"].max())
    everything = owner.browser.get(f"/api/v1/orgs/{org_id}/catalog", params={"limit": 200}).json()["items"]
    assert {i["sku"]: i["cls"] for i in everything} == expected.to_dict()

    detail = owner.browser.get(f"/api/v1/orgs/{org_id}/catalog/SKU00").json()
    assert len(detail["history"]) == 30
    assert detail["history"][0]["week"] == "2025-01-06"
    searched = owner.browser.get(f"/api/v1/orgs/{org_id}/catalog", params={"q": "sku03"}).json()
    assert [i["sku"] for i in searched["items"]] == ["SKU03"]
    assert error_code(owner.browser.get(f"/api/v1/orgs/{org_id}/catalog/NOPE")) == "sku_not_found"


def test_quarantine_reasons_and_paging(
    platform: Platform, make_account: Callable[..., Account], make_org: Callable[..., uuid.UUID]
) -> None:
    owner = make_account("owner")
    org_id = make_org(owner)
    rows = [
        "o1,A1,2025-03-03T10:00:00,5,2.50,C1",
        "o2,A1,2025-03-04T10:00:00,4,2.50,C2",
        "o3,,2025-03-04T10:00:00,4,2.50,C2",  # missing sku
        "o4,A1,not-a-date,4,2.50,C2",  # bad date
        "o5,A1,2025-03-05T10:00:00,abc,2.50,C2",  # bad number
        "o6,A1,2025-03-05T10:00:00,3,-1,C2",  # non-positive price
        "o7,POST,2025-03-05T10:00:00,1,5.00,C2",  # postage is not a product
        "o8,A1,2099-01-01T10:00:00,3,2.50,C2",  # future date
        "o2,A1,2025-03-04T10:00:00,4,2.50,C2",  # duplicate line
    ]
    result = upload_and_ingest(
        platform, owner.browser, org_id, "orders", (ORDER_HEADER + "\n".join(rows) + "\n").encode()
    )
    assert result["status"] == "accepted"
    assert result["rows_accepted"] == 2
    assert result["rows_quarantined"] == 7
    assert result["report"]["quarantine_reasons"] == {
        "bad_date": 1,
        "bad_number": 1,
        "duplicate_line": 1,
        "future_date": 1,
        "missing_value": 1,
        "non_positive_price": 1,
        "non_product_code": 1,
    }
    path = f"/api/v1/orgs/{org_id}/uploads/{result['id']}/quarantine"
    first = owner.browser.get(path, params={"limit": 3}).json()
    assert first["total"] == 7
    assert [r["row_number"] for r in first["items"]] == [3, 4, 5]
    assert first["items"][0]["reason_code"] == "missing_value"
    assert "customer_id" not in first["items"][0]["raw"]
    assert len(first["items"][0]["raw"]["customer_ref"]) == 32
    future = owner.browser.get(path, params={"reason": "future_date"}).json()
    assert [r["row_number"] for r in future["items"]] == [8]


def test_reupload_is_idempotent_and_products_inventory_update(
    platform: Platform,
    make_account: Callable[..., Account],
    make_org: Callable[..., uuid.UUID],
    owner_conn: psycopg.Connection,
) -> None:
    owner = make_account("owner")
    org_id = make_org(owner)
    as_tenant(owner_conn, org_id)
    data = to_csv(order_lines(trend_panel(n_skus=3, weeks=10)))
    first = upload(owner.browser, org_id, "orders", data, "a.csv")
    assert first.status_code == 201
    run_jobs(platform)
    again = upload(owner.browser, org_id, "orders", data, "renamed.csv")
    assert again.status_code == 200
    assert again.json()["id"] == first.json()["id"]
    assert run_jobs(platform) == 0
    count = owner_conn.execute("SELECT count(*) FROM order_lines WHERE org_id = %s", (org_id,)).fetchone()
    assert count == (len(order_lines(trend_panel(n_skus=3, weeks=10))),)
    listed = owner.browser.get(f"/api/v1/orgs/{org_id}/uploads").json()
    assert listed["total"] == 1

    products = b"sku,description,unit_cost,unit_price,moq,case_pack,lead_time_mean_weeks,lead_time_cv\n"
    products += b"SKU00,Blue mug,1.20,2.00,10,6,3,0.3\nSKU01,,,,,,,\n"
    result = upload_and_ingest(platform, owner.browser, org_id, "products", products, filename="products.csv")
    assert result["status"] == "accepted"
    rows = owner_conn.execute(
        "SELECT sku, description, unit_cost, moq, case_pack, lead_time_mean_weeks FROM products "
        "WHERE org_id = %s ORDER BY sku",
        (org_id,),
    ).fetchall()
    assert rows[0] == ("SKU00", "Blue mug", 1.2, 10, 6, 3.0)
    assert rows[1] == ("SKU01", None, None, 1, 1, None)
    # A second products file with blanks keeps stored values.
    upload_and_ingest(platform, owner.browser, org_id, "products", b"sku,moq\nSKU00,\n", filename="p2.csv")
    assert owner_conn.execute(
        "SELECT moq, description FROM products WHERE org_id = %s AND sku = 'SKU00'", (org_id,)
    ).fetchone() == (10, "Blue mug")

    snapshot = upload_and_ingest(
        platform, owner.browser, org_id, "inventory", inventory_csv(["SKU00", "SKU09"], date(2025, 3, 10), 7)
    )
    assert snapshot["status"] == "accepted"
    assert snapshot["report"]["skus_created"] == 1  # SKU09 is new
    item = owner.browser.get(f"/api/v1/orgs/{org_id}/catalog/SKU00").json()
    assert item["on_hand"] == 7
    assert item["inventory"][0]["as_of"] == "2025-03-10"


def test_upload_limits_and_rejections(
    platform: Platform, make_account: Callable[..., Account], make_org: Callable[..., uuid.UUID]
) -> None:
    owner = make_account("owner")
    org_id = make_org(owner)
    browser = owner.browser

    too_big = upload(browser, org_id, "orders", b"x" * (MAX_UPLOAD_BYTES + 10), "big.csv")
    assert too_big.status_code == 413
    bomb = gz(ORDER_HEADER.encode() + b"0" * (MAX_DECOMPRESSED_BYTES + 1))
    assert len(bomb) < 20_000
    assert error_code(upload(browser, org_id, "orders", bomb, "bomb.csv.gz")) == "decompressed_too_large"
    latin1 = (ORDER_HEADER + "o1,Caf\xe9,2025-03-03T10:00:00,1,2.0,\n").encode("latin-1")
    assert error_code(upload(browser, org_id, "orders", latin1, "latin.csv")) == "bad_encoding"
    assert (
        error_code(upload(browser, org_id, "orders", b"a,b\n1,2\n", "data.xlsx")) == "unsupported_file_type"
    )
    assert error_code(upload(browser, org_id, "orders", b"plain", "fake.csv.gz")) == "malformed_gzip"
    assert error_code(upload(browser, org_id, "orders", b"", "empty.csv")) == "empty_file"
    assert error_code(upload(browser, org_id, "nonsense", b"a\n1\n", "x.csv")) == "validation_error"
    assert run_jobs(platform) == 0

    many = ORDER_HEADER + "".join(f"m{k},A1,2025-03-03T10:00:00,1,2.0,\n" for k in range(5_001))
    rejected = upload_and_ingest(platform, browser, org_id, "orders", many.encode(), filename="many.csv")
    assert rejected["status"] == "rejected"
    assert [e["code"] for e in rejected["report"]["errors"]] == ["too_many_rows"]
    drift = upload_and_ingest(
        platform, browser, org_id, "orders", b"order,sku,date\n1,A,2025-01-01\n", filename="d.csv"
    )
    assert drift["status"] == "rejected"
    assert {e["code"] for e in drift["report"]["errors"]} >= {"missing_columns", "unexpected_columns"}
    broken = upload_and_ingest(platform, browser, org_id, "orders", b'order_id,sku\n"a,b\n', filename="q.csv")
    assert broken["status"] == "rejected"
    assert broken["report"]["errors"][0]["code"] == "malformed_csv"


def test_upload_rate_limit_and_sku_entitlement(
    platform: Platform,
    make_account: Callable[..., Account],
    make_org: Callable[..., uuid.UUID],
    owner_conn: psycopg.Connection,
) -> None:
    owner = make_account("owner")
    org_id = make_org(owner)
    skus = "".join(f"P{k:04d}\n" for k in range(501))
    over = upload_and_ingest(
        platform, owner.browser, org_id, "products", ("sku\n" + skus).encode(), filename="p.csv"
    )
    assert over["status"] == "rejected"
    error = over["report"]["errors"][0]
    assert error["code"] == "plan_limit_exceeded"
    assert error["details"] == {"entitlement": "skus", "limit": 500, "current": 0, "requested": 501}
    assert as_tenant(owner_conn, org_id).execute(
        "SELECT count(*) FROM products WHERE org_id = %s", (org_id,)
    ).fetchone() == (0,)

    owner_conn.execute(
        "INSERT INTO rate_limits (key, tokens, updated_at) VALUES (%s, 0, clock_timestamp()) "
        "ON CONFLICT (key) DO UPDATE SET tokens = 0, updated_at = clock_timestamp()",
        (bucket_key("upload_org", str(org_id)),),
    )
    limited = upload(owner.browser, org_id, "orders", b"order_id\n1\n", "x.csv")
    assert limited.status_code == 429
    assert error_code(limited) == "rate_limited"


def test_api_ingest_with_scoped_keys(
    platform: Platform,
    make_account: Callable[..., Account],
    make_org: Callable[..., uuid.UUID],
    new_browser: Callable[[], Browser],
    owner_conn: psycopg.Connection,
) -> None:
    owner = make_account("owner")
    org_id = make_org(owner)
    owner_conn.execute("UPDATE organizations SET plan = 'team' WHERE id = %s", (org_id,))
    ingest_key = create_key(owner, org_id, ["ingest:write"])
    read_key = create_key(owner, org_id, ["read"])
    script = new_browser().client
    body = to_csv(order_lines(trend_panel(n_skus=2, weeks=6)))

    accepted = script.post(
        "/api/v1/ingest/orders", content=body, headers={**bearer(ingest_key), "Content-Type": "text/csv"}
    )
    assert accepted.status_code == 201, accepted.text
    assert accepted.json()["filename"].startswith("api-ingest-")
    repeat = script.post("/api/v1/ingest/orders", content=body, headers=bearer(ingest_key))
    assert repeat.status_code == 200
    # The same lines compressed are different bytes (a new upload), but every order id is already known.
    gzipped = script.post(
        "/api/v1/ingest/orders",
        params={"filename": "night.csv.gz"},
        content=gz(body),
        headers=bearer(ingest_key),
    )
    assert gzipped.status_code == 201
    assert gzipped.json()["filename"] == "night.csv.gz"
    run_jobs(platform)
    first = script.get(
        f"/api/v1/orgs/{org_id}/uploads/{accepted.json()['id']}", headers=bearer(read_key)
    ).json()
    assert first["status"] == "accepted"
    assert first["rows_accepted"] == first["rows_total"]
    second = script.get(
        f"/api/v1/orgs/{org_id}/uploads/{gzipped.json()['id']}", headers=bearer(read_key)
    ).json()
    assert second["rows_accepted"] == 0
    assert second["report"]["quarantine_reasons"] == {"duplicate_line": second["rows_total"]}

    assert error_code(script.post("/api/v1/ingest/orders", content=body, headers=bearer(read_key))) == (
        "insufficient_scope"
    )
    no_key = script.post("/api/v1/ingest/orders", content=body, headers={"Origin": "http://testserver"})
    assert error_code(no_key) == "api_key_required"
    assert error_code(owner.browser.post("/api/v1/ingest/orders", content=body)) == "api_key_required"
    assert error_code(script.post("/api/v1/ingest/orders", content=body, headers=bearer("sw_bad_key"))) == (
        "invalid_api_key"
    )
    audit = owner_conn.execute(
        "SELECT actor_api_key_id IS NOT NULL, details->>'via' FROM audit_log WHERE org_id = %s "
        "AND action = 'upload.created' ORDER BY id LIMIT 1",
        (org_id,),
    ).fetchone()
    assert audit == (True, "api")


def test_quarantine_is_capped_columns_are_limited_and_files_are_content_addressed(
    platform: Platform,
    settings: Settings,
    make_account: Callable[..., Account],
    make_org: Callable[..., uuid.UUID],
    owner_conn: psycopg.Connection,
) -> None:
    owner = make_account("owner")
    org_id = make_org(owner)
    bad = ORDER_HEADER + "".join(f"q{k},A1,2025-03-03T10:00:00,1,0,\n" for k in range(1_200))
    data = bad.encode()
    result = upload_and_ingest(
        platform, owner.browser, org_id, "orders", data, filename="../../evil name.csv"
    )
    assert result["filename"] == "evil name.csv"
    assert result["rows_quarantined"] == 1_200
    assert result["report"]["quarantine_rows_stored"] == 1_000
    assert as_tenant(owner_conn, org_id).execute(
        "SELECT count(*) FROM quarantine_rows WHERE upload_id = %s", (result["id"],)
    ).fetchone() == (1_000,)
    stored = settings.artifact_dir / "orgs" / str(org_id) / "uploads" / hashlib.sha256(data).hexdigest()
    assert stored.read_bytes() == data
    assert sorted(p.name for p in stored.parent.iterdir()) == [stored.name]

    wide = ",".join(f"c{k}" for k in range(65)) + "\n" + ",".join("1" for _ in range(65)) + "\n"
    rejected = upload_and_ingest(
        platform, owner.browser, org_id, "orders", wide.encode(), filename="wide.csv"
    )
    assert rejected["status"] == "rejected"
    assert rejected["report"]["errors"][0]["code"] == "too_many_columns"


def test_product_edits_and_supply_settings_validation(
    platform: Platform,
    make_account: Callable[..., Account],
    make_org: Callable[..., uuid.UUID],
    owner_conn: psycopg.Connection,
) -> None:
    owner, analyst = make_account("owner"), make_account("analyst")
    org_id = make_org(owner, {Role.ANALYST: [analyst]})
    upload_and_ingest(platform, owner.browser, org_id, "products", b"sku,unit_cost,unit_price\nM1,2.0,5.0\n")
    path = f"/api/v1/orgs/{org_id}/products/M1"
    changed = analyst.browser.patch(path, {"moq": 24, "case_pack": 6, "description": "Mug", "active": False})
    assert changed.status_code == 200, changed.text
    assert changed.json() | {"unit_cost": 2.0} == changed.json()
    assert changed.json()["moq"] == 24
    assert changed.json()["active"] is False
    assert error_code(analyst.browser.patch(path, {"unit_price": 1.0})) == "price_below_cost"
    assert error_code(analyst.browser.patch(path, {"moq": None})) == "validation_error"
    assert error_code(analyst.browser.patch(path, {"moq": 0})) == "validation_error"
    assert error_code(analyst.browser.patch(path, {"lead_time_cv": 4})) == "validation_error"
    assert error_code(analyst.browser.patch(path, {"sku": "other"})) == "validation_error"
    assert error_code(analyst.browser.patch(path, {})) == "no_changes"
    audit = owner_conn.execute(
        "SELECT details FROM audit_log WHERE org_id = %s AND action = 'product.updated'", (org_id,)
    ).fetchone()
    assert audit is not None
    assert audit[0]["changes"]["moq"] == {"from": 1, "to": 24}
    catalog = owner.browser.get(f"/api/v1/orgs/{org_id}/catalog/M1").json()
    assert "inactive" in catalog["quality_flags"]

    supply_path = f"/api/v1/orgs/{org_id}/settings/supply"
    defaults = owner.browser.get(supply_path).json()
    assert defaults["service_level"] == 0.95
    assert defaults["currency"] == "GBP"
    assert defaults["updated_at"] is None
    body = {k: v for k, v in defaults.items() if k != "updated_at"}
    for field, value in (
        ("service_level", 1.0),
        ("service_level", 0.2),
        ("review_period_weeks", 0),
        ("currency", "gbp"),
        ("budget_cap", 0),
        ("rule_cover_weeks", 60),
        ("default_lead_time_mean_weeks", 0),
    ):
        response = owner.browser.client.put(
            supply_path, json={**body, field: value}, headers=owner.browser._headers(None)
        )
        assert error_code(response) == "validation_error", (field, value)
    saved = owner.browser.client.put(
        supply_path,
        json={**body, "service_level": 0.98, "budget_cap": 5000},
        headers=owner.browser._headers(None),
    )
    assert saved.status_code == 200
    assert saved.json()["service_level"] == 0.98
    assert saved.json()["updated_at"] is not None
    changes = owner_conn.execute(
        "SELECT details FROM audit_log WHERE org_id = %s AND action = 'supply_settings.updated'", (org_id,)
    ).fetchone()
    assert changes is not None
    assert changes[0]["changes"]["service_level"] == {"from": 0.95, "to": 0.98}
    forbidden = analyst.browser.client.put(supply_path, json=body, headers=analyst.browser._headers(None))
    assert error_code(forbidden) == "forbidden"


def test_product_price_below_cost_is_quarantined_and_never_blocks_other_edits(
    platform: Platform,
    make_account: Callable[..., Account],
    make_org: Callable[..., uuid.UUID],
    owner_conn: psycopg.Connection,
) -> None:
    """Regression: an upload could store a unit price below the unit cost (directly, or through a blank cell
    keeping an older value), after which every PATCH of the product, even ``{"active": false}``, failed with
    ``price_below_cost``."""
    owner = make_account("owner")
    org_id = make_org(owner)
    b = owner.browser
    header = "sku,description,unit_cost,unit_price\n"
    first = upload_and_ingest(
        platform, b, org_id, "products", f"{header}MUG1,Mug,5.00,3.00\nM2,Jug,2,5\n".encode()
    )
    assert (first["rows_accepted"], first["rows_quarantined"]) == (1, 1)
    assert first["report"]["quarantine_reasons"] == {"bad_number": 1}
    assert b.get(f"/api/v1/orgs/{org_id}/catalog/MUG1").status_code == 404
    # A blank price keeps the stored 5.0, so a cost of 6 would put the price below the cost.
    merged = upload_and_ingest(platform, b, org_id, "products", f"{header}M2,,6,\n".encode())
    assert merged["report"]["quarantine_reasons"] == {"bad_number": 1}
    raised = upload_and_ingest(platform, b, org_id, "products", f"{header}M2,,,4\n".encode())
    assert raised["rows_accepted"] == 1
    catalog = b.get(f"/api/v1/orgs/{org_id}/catalog/M2").json()
    assert (catalog["unit_cost"], catalog["unit_price"]) == (2.0, 4.0)

    # A product stored before the rule existed can still be edited without touching its prices.
    stale = as_tenant(owner_conn, org_id).execute(
        "UPDATE products SET unit_cost = 5.0, unit_price = 3.0 WHERE org_id = %s AND sku = 'M2'", (org_id,)
    )
    assert stale.rowcount == 1
    path = f"/api/v1/orgs/{org_id}/products/M2"
    deactivated = b.patch(path, {"active": False, "moq": 6})
    assert deactivated.status_code == 200, deactivated.text
    assert error_code(b.patch(path, {"unit_cost": 4.0})) == "price_below_cost"
    assert b.patch(path, {"unit_price": 5.0}).status_code == 200
