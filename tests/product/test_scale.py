"""Scale fixes keep their behaviour (docs/benchmarks/BENCHMARKS.md): the demand rebuild that sums order lines
per week in SQL gives the panel the pandas path gave from the raw lines, the ingest reference restricted to
an upload's order ids and SKUs matches the full one on them, order-line and demand writes are batched into a
few statements, and the single-SKU catalogue statement returns the page's item while staying SKU-specific."""

from __future__ import annotations

import json
import re
import uuid
from collections.abc import Callable, Iterator
from datetime import datetime, timedelta
from typing import Any

import numpy as np
import pandas as pd
import psycopg
import pytest
from platform_support import Account
from product_support import as_tenant, to_csv, upload_and_ingest
from psycopg import sql
from sqlalchemy import event

from stockwright.app.context import Platform
from stockwright.app.errors import NotFoundError
from stockwright.app.services import catalog, uploads
from stockwright.ml.constants import week_floor
from stockwright.ml.data.classify import ADI_CUTOFF, CV2_CUTOFF
from stockwright.ml.data.weekly import to_weekly

REBUILD_NOW = datetime.fromisoformat("2025-06-04T12:00:00+00:00")  # a Wednesday; its week is in progress


def _messy_lines() -> pd.DataFrame:
    """Several lines per SKU-week with fractional quantities and prices, timestamps on both sides of a week
    boundary (one with a UTC offset that moves it into the next week), a week without any line (a closure)
    and lines in the week in progress at ``REBUILD_NOW`` (outside the panel)."""
    rng = np.random.default_rng(3)
    rows: list[dict[str, Any]] = []
    start = pd.Timestamp("2025-01-06")  # a Monday
    for week in range(21):
        if week == 9:
            continue  # nobody sold anything: a closure week
        for sku in ("A-1", "B-2", "C-3"):
            if sku == "C-3" and week < 4:
                continue  # C-3 starts later
            for k in range(int(rng.integers(1, 4))):
                stamp = start + pd.Timedelta(weeks=week, days=int(rng.integers(0, 7)), hours=9 + k)
                rows.append(
                    {
                        "ordered_at": stamp.isoformat(),
                        "sku": sku,
                        "quantity": float(rng.choice([1.0, 2.5, 3.0, 0.75])),
                        "unit_price": round(float(rng.uniform(2.0, 2.6)), 2),
                    }
                )
    boundary = [
        ("2025-03-02T23:59:59", "A-1"),  # Sunday: still the week of 2025-02-24
        ("2025-03-03T00:00:00", "A-1"),  # Monday 00:00: the week of 2025-03-03
        ("2025-03-02T23:30:00-02:00", "B-2"),  # 01:30 UTC on Monday: the week of 2025-03-03
    ]
    rows += [{"ordered_at": t, "sku": s, "quantity": 2.0, "unit_price": 2.2} for t, s in boundary]
    frame = pd.DataFrame(rows)
    frame["sort"] = pd.to_datetime(frame["ordered_at"], utc=True, format="ISO8601")
    frame = frame.sort_values("sort", kind="stable").drop(columns="sort").reset_index(drop=True)
    frame.insert(0, "order_id", [f"m-{k:04d}" for k in range(len(frame))])
    frame["customer_id"] = ["" if k % 3 == 0 else f"C{k % 5}" for k in range(len(frame))]
    return frame


def _pandas_panel(rows: list[tuple[Any, ...]], now: datetime) -> pd.DataFrame:
    """The rebuild as it was before the SQL aggregation: every raw line through ``to_weekly``."""
    lines = pd.DataFrame(rows, columns=["sku", "ordered_at", "quantity", "unit_price"])
    lines["ordered_at"] = pd.to_datetime(lines["ordered_at"], utc=True).dt.tz_localize(None)
    lines["quantity"] = lines["quantity"].astype(np.float64)
    lines["unit_price"] = lines["unit_price"].astype(np.float64)
    weeks = week_floor(lines["ordered_at"])
    current_week = pd.Timestamp(week_floor(pd.DatetimeIndex([uploads.naive_utc(now)]))[0])
    panel_end = min(pd.Timestamp(weeks.max()), current_week - timedelta(weeks=1))
    calendar = pd.date_range(pd.Timestamp(weeks.min()), panel_end, freq="7D")
    closures = set(calendar.difference(pd.DatetimeIndex(weeks.unique())))
    return to_weekly(lines, panel_end=panel_end, closures=closures)


def test_sql_weekly_rebuild_matches_the_line_level_panel(
    platform: Platform,
    make_account: Callable[..., Account],
    make_org: Callable[..., uuid.UUID],
    owner_conn: psycopg.Connection,
) -> None:
    owner = make_account("owner")
    org_id = make_org(owner)
    lines = _messy_lines()
    result = upload_and_ingest(platform, owner.browser, org_id, "orders", to_csv(lines), filename="m.csv")
    assert result["status"] == "accepted"
    assert result["rows_accepted"] == len(lines), result["report"]

    summary = uploads.rebuild_demand(platform.database, org_id, now=REBUILD_NOW)
    conn = as_tenant(owner_conn, org_id)
    raw = conn.execute(
        "SELECT sku, ordered_at, quantity, unit_price FROM order_lines WHERE org_id = %s", (org_id,)
    ).fetchall()
    expected = _pandas_panel(raw, REBUILD_NOW)
    stored = pd.DataFrame(
        conn.execute(
            "SELECT sku, week, quantity, mean_price, closed FROM demand_weekly WHERE org_id = %s "
            "ORDER BY sku, week",
            (org_id,),
        ).fetchall(),
        columns=["sku", "week", "y", "price", "closed"],
    )
    assert summary == {"rows": len(expected), "skus": 3, "weeks": expected["week"].nunique()}
    assert len(stored) == len(expected)
    assert stored["sku"].tolist() == expected["sku"].tolist()
    assert pd.to_datetime(stored["week"]).tolist() == expected["week"].tolist()
    assert stored["closed"].tolist() == expected["closed"].tolist()
    assert np.allclose(stored["y"].to_numpy(dtype=float), expected["y"].to_numpy(), rtol=1e-12, atol=0)
    price = stored["price"].to_numpy(dtype=float)
    assert np.array_equal(np.isnan(price), expected["price"].isna().to_numpy())
    assert np.allclose(price, expected["price"].to_numpy(), rtol=1e-12, atol=0, equal_nan=True)
    # The fixture exercises what it claims: a closure, the in-progress week left out, the offset line.
    assert stored.loc[stored["closed"], "week"].nunique() == 1
    assert pd.to_datetime(stored["week"]).max() < pd.Timestamp("2025-06-02")
    b_week = stored.loc[(stored["sku"] == "B-2") & (stored["week"] == pd.Timestamp("2025-03-03").date())]
    assert float(b_week["y"].iloc[0]) >= 2.0


@pytest.mark.parametrize("quantity", [0, -3, 1_000_000_001])
def test_database_refuses_order_lines_outside_the_quantity_bounds(
    platform: Platform,
    make_account: Callable[..., Account],
    make_org: Callable[..., uuid.UUID],
    owner_conn: psycopg.Connection,
    quantity: int,
) -> None:
    owner = make_account("owner")
    org_id = make_org(owner)
    loaded = upload_and_ingest(
        platform, owner.browser, org_id, "orders", to_csv(_messy_lines()), filename="m.csv"
    )
    # A zero line next to a positive one in the same week would be hidden by the weekly sum, and a huge one
    # overflowed it (SEC-12); the check constraint keeps both out of order_lines in the first place.
    with pytest.raises(psycopg.errors.CheckViolation, match="ck_order_lines_quantity_in_range"):
        as_tenant(owner_conn, org_id).execute(
            "INSERT INTO order_lines (org_id, upload_id, order_id, sku, ordered_at, quantity, unit_price) "
            "VALUES (%s, %s, 'bad-1', 'A-1', '2025-01-08T10:00:00+00:00', %s, 2.0)",
            (org_id, loaded["id"], quantity),
        )
    owner_conn.rollback()


def test_weekly_panel_refuses_a_week_whose_smallest_line_is_not_positive() -> None:
    # Defence in depth behind the constraint: one SKU-week summing to 5 that contains a zero line.
    week = datetime.fromisoformat("2025-01-06T00:00:00")
    hidden_zero = [("A-1", week, 5.0, 2.0, 0.0, 2)]
    with pytest.raises(ValueError, match="positive, finite quantities"):
        uploads._weekly_demand(hidden_zero, REBUILD_NOW)
    panel = uploads._weekly_demand([("A-1", week, 5.0, 2.0, 1.0, 2)], REBUILD_NOW)
    assert float(panel.loc[panel["week"] == pd.Timestamp(week), "y"].iloc[0]) == 5.0


def test_restricted_ingest_reference_matches_the_full_reference(
    platform: Platform,
    make_account: Callable[..., Account],
    make_org: Callable[..., uuid.UUID],
) -> None:
    owner = make_account("owner")
    org_id = make_org(owner)
    lines = _messy_lines()
    upload_and_ingest(platform, owner.browser, org_id, "orders", to_csv(lines), filename="m.csv")
    asked_ids = {"m-0000", "m-0007", "never-seen"}
    asked_skus = {"A-1", "C-3", "Z-9"}
    with platform.database.tenant_tx(org_id) as db:
        full = uploads.ingest_reference(db, org_id)
        restricted = uploads.ingest_reference(db, org_id, order_ids=asked_ids, skus=asked_skus)
    assert full.known_order_ids == frozenset(lines["order_id"])
    assert restricted.known_order_ids == {"m-0000", "m-0007"}
    assert sorted(restricted.sku_stats.index) == ["A-1", "C-3"]
    pd.testing.assert_frame_equal(restricted.sku_stats, full.sku_stats.loc[["A-1", "C-3"]])
    with platform.database.tenant_tx(org_id) as db:
        nothing = uploads.ingest_reference(db, org_id, order_ids=set(), skus=set())
    assert nothing.known_order_ids == frozenset()
    assert nothing.sku_stats.empty


def test_upload_keys_match_headers_and_cells_like_the_contracts() -> None:
    frame = pd.DataFrame({" Order_ID ": ["  o-1 ", "", "o-2", "o-1"], "SKU": ["a", " b", "", "a "]})
    assert uploads.upload_keys(frame, "order_id") == {"o-1", "o-2"}
    assert uploads.upload_keys(frame, "sku") == {"a", "b"}
    assert uploads.upload_keys(frame, "customer_id") == set()


@pytest.fixture
def statements(platform: Platform) -> Iterator[list[str]]:
    """SQL statements the application engine sends while the test runs."""
    seen: list[str] = []

    def record(_conn: Any, _cursor: Any, statement: str, *_args: Any) -> None:
        seen.append(statement)

    engine = platform.database.engine
    event.listen(engine, "before_cursor_execute", record)
    try:
        yield seen
    finally:
        event.remove(engine, "before_cursor_execute", record)


def test_order_lines_with_mixed_customers_and_the_panel_are_written_in_few_statements(
    platform: Platform,
    make_account: Callable[..., Account],
    make_org: Callable[..., uuid.UUID],
    owner_conn: psycopg.Connection,
    statements: list[str],
) -> None:
    owner = make_account("owner")
    org_id = make_org(owner)
    lines = _messy_lines()
    assert len(lines) > 100
    assert lines["customer_id"].eq("").any()
    assert lines["customer_id"].ne("").any()
    upload_and_ingest(platform, owner.browser, org_id, "orders", to_csv(lines), filename="m.csv")
    line_inserts = [s for s in statements if s.lstrip().upper().startswith("INSERT INTO ORDER_LINES")]
    demand_inserts = [s for s in statements if s.lstrip().upper().startswith("INSERT INTO DEMAND_WEEKLY")]
    assert len(line_inserts) == 1
    assert len(demand_inserts) == 1
    stored = as_tenant(owner_conn, org_id).execute(
        "SELECT count(*) FILTER (WHERE customer_ref IS NULL), count(*) FROM order_lines WHERE org_id = %s",
        (org_id,),
    )
    assert stored.fetchone() == (int(lines["customer_id"].eq("").sum()), len(lines))


def test_demand_write_stores_weeks_without_a_price_as_null(
    platform: Platform,
    make_account: Callable[..., Account],
    make_org: Callable[..., uuid.UUID],
    owner_conn: psycopg.Connection,
) -> None:
    owner = make_account("owner")
    org_id = make_org(owner)
    demand = pd.DataFrame(
        {
            "sku": ["A-1", "A-1"],
            "week": pd.to_datetime(["2025-01-06", "2025-01-13"]),
            "y": [0.0, 0.0],
            "price": [np.nan, np.nan],  # every price missing: the column's array is all NULL
            "closed": [False, True],
        }
    )
    assert uploads._write_demand(platform.database, org_id, demand, lines_read=0) == {
        "rows": 2,
        "skus": 1,
        "weeks": 2,
    }
    rows = as_tenant(owner_conn, org_id).execute(
        "SELECT week::text, quantity, mean_price, closed FROM demand_weekly WHERE org_id = %s ORDER BY week",
        (org_id,),
    )
    assert rows.fetchall() == [("2025-01-06", 0.0, None, False), ("2025-01-13", 0.0, None, True)]
    empty = demand.iloc[0:0]
    assert uploads._write_demand(platform.database, org_id, empty, lines_read=0) == {
        "rows": 0,
        "skus": 0,
        "weeks": 0,
    }


def _plan_nodes(node: dict[str, Any]) -> Iterator[dict[str, Any]]:
    yield node
    for child in node.get("Plans", []):
        yield from _plan_nodes(child)


def test_single_sku_catalogue_entry_matches_the_page_and_stays_sku_specific(
    platform: Platform,
    make_account: Callable[..., Account],
    make_org: Callable[..., uuid.UUID],
    owner_conn: psycopg.Connection,
) -> None:
    owner = make_account("owner")
    org_id = make_org(owner)
    upload_and_ingest(platform, owner.browser, org_id, "orders", to_csv(_messy_lines()), filename="m.csv")
    with platform.database.tenant_tx(org_id) as db:
        page = catalog.list_catalog(
            db, platform.settings, org_id, query=None, demand_class=None, sort="sku", offset=0, limit=50
        )
        entries = [catalog.catalog_entry(db, platform.settings, org_id, item["sku"]) for item in page.items]
        with pytest.raises(NotFoundError):
            catalog.catalog_entry(db, platform.settings, org_id, "no-such-sku")
    assert [item["sku"] for item in page.items] == ["A-1", "B-2", "C-3"]
    assert entries == page.items

    # In a cached generic plan (what a pooled connection may settle on), the SKU must still restrict the
    # per-SKU aggregates rather than filter a result computed for every SKU. Which scan the planner picks
    # depends on the table's statistics (a bitmap scan once other tenants' rows fill the table), so each
    # scan strategy is checked in turn.
    numbered = {"org": "$1", "adi_cutoff": "$2", "cv2_cutoff": "$3", "sku": "$4"}
    statement = re.sub(r"(?<!:):(\w+)", lambda m: numbered[m.group(1)], catalog._CATALOG_ENTRY_SQL)
    conn = as_tenant(owner_conn, org_id)
    strategies = {
        "planner's choice": (),
        "bitmap scan": ("enable_indexscan", "enable_indexonlyscan", "enable_seqscan"),
        "sequential scan": ("enable_indexscan", "enable_indexonlyscan", "enable_bitmapscan"),
    }
    seen: dict[str, set[str]] = {}
    for strategy, disabled in strategies.items():
        plan = _generic_plan(conn, statement, disabled, (str(org_id), ADI_CUTOFF, CV2_CUTOFF, "B-2"))
        scans = [node for node in _plan_nodes(plan) if node.get("Relation Name") == "demand_weekly"]
        seen[strategy] = {node["Node Type"] for node in scans}
        conditions = ("Index Cond", "Recheck Cond", "Filter")
        restricted = [n for n in scans if any("$4" in str(n.get(key, "")) for key in conditions)]
        assert restricted, (strategy, scans)
    # The strategies really produced different scans of demand_weekly.
    assert "Bitmap Heap Scan" in seen["bitmap scan"], seen
    assert "Seq Scan" in seen["sequential scan"], seen


def _generic_plan(
    conn: psycopg.Connection, statement: str, disabled: tuple[str, ...], arguments: tuple[Any, ...]
) -> dict[str, Any]:
    """The generic plan of ``statement`` (``$n`` parameters) with the given planner methods switched off."""
    conn.execute("SET plan_cache_mode = force_generic_plan")
    for setting in disabled:
        conn.execute(sql.SQL("SET {} = off").format(sql.Identifier(setting)))
    try:
        # Simple-query protocol: the $n placeholders belong to the prepared statement, not to this command.
        prepared = conn.pgconn.exec_(
            f"PREPARE bench_entry(uuid, float8, float8, text) AS {statement}".encode()
        )
        assert prepared.status == psycopg.pq.ExecStatus.COMMAND_OK, prepared.error_message
        values = sql.SQL(", ").join(map(sql.Literal, arguments))
        explain = sql.SQL("EXPLAIN (FORMAT JSON) EXECUTE bench_entry({})").format(values)
        explained = conn.pgconn.exec_(explain.as_bytes(conn))
        assert explained.status == psycopg.pq.ExecStatus.TUPLES_OK, explained.error_message
        plan: dict[str, Any] = json.loads(explained.get_value(0, 0) or b"[]")[0]["Plan"]
    finally:
        conn.execute("DEALLOCATE ALL")
        conn.execute("RESET plan_cache_mode")
        for setting in disabled:
            conn.execute(sql.SQL("RESET {}").format(sql.Identifier(setting)))
    return plan
