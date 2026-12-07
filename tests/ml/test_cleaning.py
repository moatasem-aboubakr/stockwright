"""Pre-registered cleaning rules (PREREGISTRATION §2.1) and the cancellation matcher."""

from __future__ import annotations

import json
from typing import Any

import numpy as np
import pandas as pd
import pytest
from hypothesis import given, settings
from hypothesis import strategies as st

from stockwright.ml.data.cancellations import match_cancellations
from stockwright.ml.data.cleaning import RAW_COLUMNS, clean_online_retail

# Bracketing rows: a Tuesday 2010-01-05 start and Friday 2010-02-12 end make the first week (2010-01-04) and
# the last week (2010-02-08) partial, leaving the panel 2010-01-11 ... 2010-02-01.
EDGE_FIRST = pd.Timestamp("2010-01-05 09:00")
EDGE_LAST = pd.Timestamp("2010-02-12 15:00")


def line(
    invoice: str = "500001",
    stock_code: str = "85123A",
    *,
    quantity: int = 6,
    when: str | pd.Timestamp = "2010-01-12 10:00",
    price: float = 2.55,
    customer: int | None = 13085,
    description: str = "WHITE HANGING HEART",
    country: str = "United Kingdom",
) -> dict[str, Any]:
    return {
        "invoice": invoice,
        "stock_code": stock_code,
        "description": description,
        "quantity": quantity,
        "invoice_date": pd.Timestamp(when),
        "price": price,
        "customer_id": customer,
        "country": country,
    }


def raw_frame(*rows: dict[str, Any], edges: bool = True) -> pd.DataFrame:
    body = list(rows)
    if edges:
        body = [line("400000", "10001", when=EDGE_FIRST), *body, line("400001", "10002", when=EDGE_LAST)]
    frame = pd.DataFrame(body, columns=list(RAW_COLUMNS))
    frame["customer_id"] = frame["customer_id"].astype("Int64")
    frame["invoice_date"] = frame["invoice_date"].astype("datetime64[us]")
    return frame


def test_rule_1_drops_letter_prefixed_invoices_except_cancellations() -> None:
    raw = raw_frame(
        line("A563185", price=-11062.06), line("C500002", quantity=-1, customer=None), line("500003")
    )
    lines, report = clean_online_retail(raw)
    assert report.removed("1_letter_invoice_not_cancellation") == 1
    assert report.removed("4b_cancellation_line") == 1
    assert lines["order_id"].tolist() == ["500003"]


@pytest.mark.parametrize(
    ("code", "kept"),
    [
        ("85123A", True),
        ("85123ab", True),
        ("22423", True),
        ("POST", False),
        ("DOT", False),
        ("M", False),
        ("C2", False),
        ("BANK CHARGES", False),
        ("gift_0001_10", False),
        ("TEST001", False),
        ("123456", False),
        ("85123ABC", False),
        ("8512", False),
    ],
)
def test_rule_2_keeps_only_product_codes(code: str, kept: bool) -> None:
    lines, report = clean_online_retail(raw_frame(line(stock_code=code)))
    assert report.removed("2_non_product_stock_code") == (0 if kept else 1)
    assert (code in lines["sku"].tolist()) is kept


def test_rule_3_drops_exact_duplicates_only() -> None:
    original = line()
    raw = raw_frame(original, dict(original), {**original, "description": "OTHER TEXT"})
    lines, report = clean_online_retail(raw)
    assert report.removed("3_exact_duplicate") == 1
    assert len(lines) == 2


def test_rule_4_removes_most_recent_matching_sale_within_30_days() -> None:
    raw = raw_frame(
        line("500001", when="2010-01-11 09:00"),
        line("500002", when="2010-01-20 09:00"),
        line("C500003", quantity=-6, when="2010-01-25 09:00"),
    )
    lines, report = clean_online_retail(raw)
    assert report.removed("4a_sale_removed_by_cancellation") == 1
    assert report.removed("4b_cancellation_line") == 1
    assert lines["order_id"].tolist() == ["500001"]
    assert (report.matched_cancellations, report.unmatched_cancellations) == (1, 0)


@pytest.mark.parametrize(
    ("sale", "cancellation", "matched"),
    [
        pytest.param(
            line(when="2010-01-11 09:00"),
            line("C9", quantity=-6, when="2010-02-10 09:00"),
            True,
            id="exactly-30-days",
        ),
        pytest.param(
            line(when="2010-01-11 09:00"),
            line("C9", quantity=-6, when="2010-02-10 09:01"),
            False,
            id="30-days-and-a-minute",
        ),
        pytest.param(
            line(when="2010-01-20 09:00"),
            line("C9", quantity=-5, when="2010-01-21 09:00"),
            False,
            id="different-quantity",
        ),
        pytest.param(
            line(when="2010-01-20 09:00"),
            line("C9", quantity=-6, when="2010-01-21", stock_code="22423"),
            False,
            id="different-sku",
        ),
        pytest.param(
            line(when="2010-01-20 09:00"),
            line("C9", quantity=-6, when="2010-01-21", customer=99),
            False,
            id="different-customer",
        ),
        pytest.param(
            line(when="2010-01-20 09:00", customer=None),
            line("C9", quantity=-6, when="2010-01-21", customer=None),
            False,
            id="no-customer-id",
        ),
        pytest.param(
            line(when="2010-01-22 09:00"),
            line("C9", quantity=-6, when="2010-01-21 09:00"),
            False,
            id="sale-after-cancellation",
        ),
        pytest.param(
            line(when="2010-01-21 09:00"),
            line("C9", quantity=-6, when="2010-01-21 09:00"),
            True,
            id="same-instant",
        ),
    ],
)
def test_rule_4_matching_conditions(
    sale: dict[str, Any], cancellation: dict[str, Any], matched: bool
) -> None:
    lines, report = clean_online_retail(raw_frame(sale, cancellation))
    assert report.matched_cancellations == int(matched)
    assert report.unmatched_cancellations == int(not matched)
    assert len(lines) == (0 if matched else 1)  # the bracketing edge lines are dropped by rule 7
    assert report.removed("4b_cancellation_line") == 1


def test_rule_4_is_one_to_one() -> None:
    raw = raw_frame(
        line("500001", when="2010-01-12 09:00"),
        line("500002", when="2010-01-13 09:00"),
        line("C500003", quantity=-6, when="2010-01-14 09:00"),
        line("C500004", quantity=-6, when="2010-01-15 09:00"),
        line("C500005", quantity=-6, when="2010-01-16 09:00"),
    )
    lines, report = clean_online_retail(raw)
    assert report.removed("4a_sale_removed_by_cancellation") == 2
    assert (report.matched_cancellations, report.unmatched_cancellations) == (2, 1)
    assert lines.empty


def test_rule_4_unmatched_cancellation_does_not_create_negative_demand() -> None:
    raw = raw_frame(line("500001", when="2010-01-12"), line("C500002", quantity=-3, when="2010-01-13"))
    lines, _ = clean_online_retail(raw)
    assert lines["quantity"].tolist() == [6.0]


def test_rule_5_drops_non_positive_quantity_or_price() -> None:
    raw = raw_frame(line("500001", price=0.0), line("500002", quantity=-4), line("500003"))
    lines, report = clean_online_retail(raw)
    assert report.removed("5_non_positive_quantity_or_price") == 2
    assert lines["order_id"].tolist() == ["500003"]


def test_rule_7_partial_edge_weeks_and_closures() -> None:
    raw = raw_frame(line("500001", when="2010-01-11 08:00"), line("500002", when="2010-02-01 12:00"))
    lines, report = clean_online_retail(raw)
    assert report.removed("7_partial_edge_week") == 2
    assert report.panel_start == pd.Timestamp("2010-01-11")
    assert report.panel_end == pd.Timestamp("2010-02-01")
    assert report.closed_weeks == [pd.Timestamp("2010-01-18"), pd.Timestamp("2010-01-25")]
    assert lines["order_id"].tolist() == ["500001", "500002"]


def test_rule_7_keeps_an_edge_week_the_extract_covers_completely() -> None:
    raw = raw_frame(
        line("500001", when="2010-01-04 00:00"), line("500002", when="2010-01-10 23:59"), edges=False
    )
    lines, report = clean_online_retail(raw)
    assert report.removed("7_partial_edge_week") == 0
    assert report.panel_start == report.panel_end == pd.Timestamp("2010-01-04")
    assert len(lines) == 2


def test_report_accounts_for_every_row_and_serialises() -> None:
    raw = raw_frame(
        line("A1"),
        line(stock_code="POST"),
        line("500001"),
        line("500001"),
        line("500002", when="2010-01-19"),
        line("C500003", quantity=-6, when="2010-01-20"),
        line("500004", price=0.0),
        line("500005", quantity=500, when="2010-01-26"),
        line("500006", quantity=6, when="2010-01-27"),
    )
    lines, report = clean_online_retail(raw)
    assert report.input_rows - sum(n for _, n in report.rows) == report.output_rows == len(lines)
    assert [rule for rule, _ in report.rows] == [
        "1_letter_invoice_not_cancellation",
        "2_non_product_stock_code",
        "3_exact_duplicate",
        "4a_sale_removed_by_cancellation",
        "4b_cancellation_line",
        "5_non_positive_quantity_or_price",
        "7_partial_edge_week",
    ]
    assert report.large_order_lines == 1  # 500 units against a SKU median of 6
    assert json.loads(json.dumps(report.to_dict()))["panel_end"] == "2010-02-01"


def test_output_matches_order_lines_contract() -> None:
    lines, _ = clean_online_retail(raw_frame(line(), line("500009", customer=None)))
    assert list(lines.columns) == ["order_id", "sku", "ordered_at", "quantity", "unit_price", "customer_id"]
    assert lines["ordered_at"].dtype == np.dtype("datetime64[ns]")
    assert lines["quantity"].dtype == np.float64
    assert lines["customer_id"].tolist()[0] == "13085"
    assert lines["customer_id"].isna().tolist() == [False, True]


def test_rejects_missing_columns_and_values() -> None:
    with pytest.raises(ValueError, match="lacks columns"):
        clean_online_retail(raw_frame(line()).drop(columns="price"))
    broken = raw_frame(line())
    broken.loc[1, "quantity"] = None
    with pytest.raises(ValueError, match="quantity"):
        clean_online_retail(broken)


# ----------------------------------------------------------------------------------------------------
# The fast matcher against a direct transcription of the rule.
# ----------------------------------------------------------------------------------------------------


def brute_force_match(events: pd.DataFrame, window: pd.Timedelta) -> tuple[set[int], set[int]]:
    """Cancellations in time order; each takes the most recent unmatched eligible sale (later row on ties)."""
    taken: set[int] = set()
    matched: set[int] = set()
    cancels = events.loc[events["cancel"] & events["customer"].notna()].sort_values(
        ["t", "pos"], kind="stable"
    )
    times = events["t"].to_numpy()
    for pos in cancels["pos"].tolist():
        c = events.loc[pos]
        eligible = events.loc[
            ~events["cancel"]
            & (events["customer"] == c["customer"]).fillna(False)
            & (events["sku"] == c["sku"])
            & (events["qty"] == -c["qty"])
            & (times <= times[pos])
            & (times[pos] - times <= window.to_timedelta64())
            & ~events["pos"].isin(taken)
        ]
        if not eligible.empty:
            taken.add(int(eligible.sort_values(["t", "pos"])["pos"].iloc[-1]))
            matched.add(pos)
    return taken, matched


@settings(max_examples=60, deadline=None)
@given(
    st.lists(
        st.tuples(
            st.booleans(),
            st.sampled_from(["c1", "c2", None]),
            st.sampled_from(["A", "B"]),
            st.integers(1, 2),
            st.integers(0, 60),
        ),
        min_size=1,
        max_size=25,
    )
)
def test_matcher_agrees_with_brute_force(rows: list[tuple[bool, str | None, str, int, int]]) -> None:
    events = pd.DataFrame(
        {
            "cancel": [r[0] for r in rows],
            "customer": pd.array([r[1] for r in rows], dtype="string"),
            "sku": [r[2] for r in rows],
            "qty": [-r[3] if r[0] else r[3] for r in rows],
            "t": [pd.Timestamp("2010-01-01") + pd.Timedelta(days=r[4]) for r in rows],
            "pos": range(len(rows)),
        }
    )
    window = pd.Timedelta(days=30)
    match = match_cancellations(
        customer=events["customer"],
        sku=events["sku"],
        quantity=events["qty"],
        timestamp=events["t"],
        is_sale=~events["cancel"].to_numpy(),
        is_cancellation=events["cancel"].to_numpy(),
        window=window,
    )
    sales, cancels = brute_force_match(events, window)
    assert set(np.flatnonzero(match.sale_removed)) == sales
    assert set(np.flatnonzero(match.cancellation_matched)) == cancels


def test_matcher_rejects_inconsistent_inputs() -> None:
    s = pd.Series(["a", "b"])
    t = pd.Series(pd.to_datetime(["2010-01-01", "2010-01-02"]))
    q = pd.Series([1.0, -1.0])
    with pytest.raises(ValueError, match="both a sale and a cancellation"):
        match_cancellations(
            customer=s,
            sku=s,
            quantity=q,
            timestamp=t,
            is_sale=np.array([True, True]),
            is_cancellation=np.array([False, True]),
        )
    with pytest.raises(ValueError, match="sku has 1 rows"):
        match_cancellations(
            customer=s,
            sku=s.iloc[:1],
            quantity=q,
            timestamp=t,
            is_sale=np.array([True, False]),
            is_cancellation=np.array([False, True]),
        )
