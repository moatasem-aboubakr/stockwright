"""Ingest contracts: file-level rejection, row reason codes and the five pre-registered fault types (H5)."""

from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from stockwright.ml.data.contracts import (
    MAX_LINE_VALUE,
    IngestReference,
    IssueCode,
    Limits,
    ReasonCode,
    out_of_sequence_rows,
    validate_inventory,
    validate_order_lines,
    validate_products,
)

AS_OF = pd.Timestamp("2011-12-10")


def as_upload(lines: pd.DataFrame) -> pd.DataFrame:
    """OrderLines rendered the way a CSV upload arrives: every cell a string."""
    return pd.DataFrame(
        {
            "order_id": lines["order_id"].astype(str),
            "sku": lines["sku"].astype(str),
            "ordered_at": lines["ordered_at"].dt.strftime("%Y-%m-%dT%H:%M:%S"),
            "quantity": lines["quantity"].map("{:g}".format),
            "unit_price": lines["unit_price"].map("{:g}".format),
            "customer_id": lines["customer_id"].astype(str),
        }
    )


@pytest.fixture
def upload(order_lines: pd.DataFrame) -> pd.DataFrame:
    return as_upload(order_lines)


def quarantined_rows(result_reasons: pd.DataFrame, code: ReasonCode) -> set[int]:
    return set(result_reasons.loc[result_reasons["reason_code"] == code.value, "row_number"])


def test_clean_upload_is_accepted_whole(upload: pd.DataFrame, order_lines: pd.DataFrame) -> None:
    result = validate_order_lines(upload, as_of=AS_OF)
    assert not result.rejected
    assert result.quarantined.empty
    assert result.warnings == []
    pd.testing.assert_frame_equal(result.accepted, order_lines, check_dtype=False)
    assert result.accepted["ordered_at"].dtype == np.dtype("datetime64[ns]")
    assert result.accepted["quantity"].dtype == np.float64


# ----------------------------------------------------------------------------------------------------
# Fault 1: unit x1000 batch
# ----------------------------------------------------------------------------------------------------


def test_quantity_x1000_block_is_quarantined(upload: pd.DataFrame) -> None:
    block = np.arange(1000, 1150)
    upload.loc[block, "quantity"] = (upload.loc[block, "quantity"].astype(float) * 1000).map("{:g}".format)
    result = validate_order_lines(upload, as_of=AS_OF)
    assert quarantined_rows(result.quarantined, ReasonCode.UNIT_SCALE_JUMP) == set(block + 1)
    assert len(result.quarantined) == block.size


def test_price_x1000_block_is_quarantined(upload: pd.DataFrame) -> None:
    block = np.arange(200, 260)
    upload.loc[block, "unit_price"] = (upload.loc[block, "unit_price"].astype(float) * 1000).map(
        "{:g}".format
    )
    result = validate_order_lines(upload, as_of=AS_OF)
    assert quarantined_rows(result.quarantined, ReasonCode.UNIT_SCALE_JUMP) == set(block + 1)


def test_scaled_multi_line_order_is_quarantined_including_small_lines() -> None:
    skus = [f"S{i}" for i in range(4)]
    history = [
        {
            "order_id": f"H{k}",
            "sku": s,
            "ordered_at": f"2011-03-{1 + k:02d}T10:00:00",
            "quantity": "10",
            "unit_price": "2.5",
        }
        for k in range(6)
        for s in skus
    ]
    # One order with every line x1000; the 0.5-unit-equivalent line is only 50x its SKU median on its own.
    scaled = [
        {"order_id": "BIG", "sku": s, "ordered_at": "2011-03-20T10:00:00", "quantity": q, "unit_price": "2.5"}
        for s, q in zip(skus, ["10000", "20000", "500", "10000"], strict=True)
    ]
    result = validate_order_lines(pd.DataFrame(history + scaled), as_of=AS_OF)
    assert quarantined_rows(result.quarantined, ReasonCode.UNIT_SCALE_JUMP) == {25, 26, 27, 28}


def test_reference_medians_catch_a_sku_with_few_lines_in_the_file() -> None:
    stats = pd.DataFrame({"median_quantity": [10.0], "median_price": [2.0], "n_lines": [40]}, index=["A1"])
    upload = pd.DataFrame(
        {
            "order_id": ["1", "2"],
            "sku": ["A1", "A1"],
            "ordered_at": ["2011-05-02T09:00:00", "2011-05-03T09:00:00"],
            "quantity": ["12", "12000"],
            "unit_price": ["2", "2"],
        }
    )
    without = validate_order_lines(upload, as_of=AS_OF)
    with_reference = validate_order_lines(upload, as_of=AS_OF, reference=IngestReference(stats))
    assert without.quarantined.empty  # two lines are too few for an in-file median
    assert quarantined_rows(with_reference.quarantined, ReasonCode.UNIT_SCALE_JUMP) == {2}


def test_large_but_plausible_line_is_kept_and_flagged(upload: pd.DataFrame) -> None:
    sku = upload["sku"].iloc[0]
    rows = upload.index[upload["sku"] == sku]
    median = upload.loc[rows, "quantity"].astype(float).median()
    upload.loc[rows[5], "quantity"] = f"{30 * median:g}"
    result = validate_order_lines(upload, as_of=AS_OF)
    assert result.quarantined.empty
    assert int(rows[5]) + 1 in set(result.flagged["row_number"])
    assert set(result.flagged["reason_code"]) == {ReasonCode.QUANTITY_OUTLIER.value}


# ----------------------------------------------------------------------------------------------------
# Fault 2: duplicated invoices
# ----------------------------------------------------------------------------------------------------


def test_duplicated_invoices_within_file(upload: pd.DataFrame) -> None:
    copies = upload.iloc[300:340]
    doubled = pd.concat([upload, copies], ignore_index=True)
    result = validate_order_lines(doubled, as_of=AS_OF)
    first_copy_row = len(upload) + 1
    assert quarantined_rows(result.quarantined, ReasonCode.DUPLICATE_LINE) == set(
        range(first_copy_row, first_copy_row + len(copies))
    )
    assert len(result.accepted) == len(upload)


def test_invoices_already_ingested_are_duplicates(order_lines: pd.DataFrame, upload: pd.DataFrame) -> None:
    reference = IngestReference.from_order_lines(order_lines.iloc[:500])
    result = validate_order_lines(upload, as_of=AS_OF, reference=reference)
    assert quarantined_rows(result.quarantined, ReasonCode.DUPLICATE_LINE) == set(range(1, 501))
    assert len(result.accepted) == len(upload) - 500


def test_reference_requires_its_columns() -> None:
    with pytest.raises(ValueError, match="median_price"):
        IngestReference(pd.DataFrame({"median_quantity": [1.0], "n_lines": [5]}))


# ----------------------------------------------------------------------------------------------------
# Fault 3: shifted date column
# ----------------------------------------------------------------------------------------------------


def shift(upload: pd.DataFrame, rows: np.ndarray, offset: pd.Timedelta) -> pd.DataFrame:
    shifted = pd.to_datetime(upload.loc[rows, "ordered_at"]) + offset
    upload.loc[rows, "ordered_at"] = shifted.dt.strftime("%Y-%m-%dT%H:%M:%S")
    return upload


def test_dates_shifted_past_as_of_are_future_dates(upload: pd.DataFrame) -> None:
    block = np.arange(len(upload) - 100, len(upload))
    result = validate_order_lines(shift(upload, block, pd.Timedelta(days=730)), as_of=AS_OF)
    assert quarantined_rows(result.quarantined, ReasonCode.FUTURE_DATE) == set(block + 1)


@pytest.mark.parametrize("offset_days", [365, -90, 60])
def test_block_shifted_inside_history_breaks_the_sequence(upload: pd.DataFrame, offset_days: int) -> None:
    block = np.arange(400, 700)  # spring 2010: even +365 days stays before as_of
    result = validate_order_lines(shift(upload, block, pd.Timedelta(days=offset_days)), as_of=AS_OF)
    assert quarantined_rows(result.quarantined, ReasonCode.DATE_SHIFT_SUSPECTED) == set(block + 1)


def test_order_with_lines_on_different_dates_is_suspect() -> None:
    upload = pd.DataFrame(
        {
            "order_id": ["7", "7", "8"],
            "sku": ["A", "B", "A"],
            "ordered_at": ["2011-05-02T09:00:00", "2011-06-02T09:00:00", "2011-05-03T09:00:00"],
            "quantity": ["1", "1", "1"],
            "unit_price": ["1", "1", "1"],
        }
    )
    result = validate_order_lines(upload, as_of=AS_OF)
    assert quarantined_rows(result.quarantined, ReasonCode.DATE_SHIFT_SUSPECTED) == {1, 2}


def test_trading_gap_and_descending_export_are_not_flagged(upload: pd.DataFrame) -> None:
    dates = pd.to_datetime(upload["ordered_at"])
    gap = upload.loc[(dates < pd.Timestamp("2010-06-01")) | (dates >= pd.Timestamp("2010-09-01"))]
    assert validate_order_lines(gap, as_of=AS_OF).quarantined.empty
    descending = upload.iloc[::-1].reset_index(drop=True)
    assert validate_order_lines(descending, as_of=AS_OF).quarantined.empty


def test_sequence_check_is_skipped_for_unsorted_files() -> None:
    days = np.random.default_rng(0).permutation(np.arange(0.0, 700.0))
    flagged = out_of_sequence_rows(days, jump_days=28, min_sorted_share=0.9, max_runs=2000)
    assert not flagged.any()


def test_out_of_sequence_rows_on_a_hand_made_sequence() -> None:
    days = np.array([0, 1, 2, 3, 400, 401, 402, 4, 5, 6, 7, 100, 101], dtype=float)
    flagged = out_of_sequence_rows(days, jump_days=28, min_sorted_share=0.6, max_runs=10)
    assert np.flatnonzero(flagged).tolist() == [4, 5, 6]


# ----------------------------------------------------------------------------------------------------
# Fault 4: schema drift (file-level reject)
# ----------------------------------------------------------------------------------------------------


def test_renamed_column_rejects_the_file_with_a_hint(upload: pd.DataFrame) -> None:
    result = validate_order_lines(upload.rename(columns={"quantity": "qty"}), as_of=AS_OF)
    assert result.rejected
    codes = {e.code for e in result.errors}
    assert codes == {IssueCode.MISSING_COLUMNS, IssueCode.UNEXPECTED_COLUMNS}
    missing = next(e for e in result.errors if e.code is IssueCode.MISSING_COLUMNS)
    assert missing.details["renamed_candidates"] == {"quantity": "qty"}
    assert result.accepted.empty
    assert result.quarantined.empty


@pytest.mark.parametrize(
    ("mutate", "code"),
    [
        (lambda df: df.drop(columns="unit_price"), IssueCode.MISSING_COLUMNS),
        (lambda df: df.assign(discount="0"), IssueCode.UNEXPECTED_COLUMNS),
        (lambda df: df.set_axis([*df.columns[:-1], "SKU"], axis=1), IssueCode.DUPLICATE_COLUMNS),
        (lambda df: df.iloc[:0], IssueCode.EMPTY_FILE),
    ],
)
def test_schema_drift_rejects(upload: pd.DataFrame, mutate: object, code: IssueCode) -> None:
    assert callable(mutate)
    result = validate_order_lines(mutate(upload), as_of=AS_OF)
    assert code in {e.code for e in result.errors}
    assert result.accepted.empty


def test_headers_are_matched_case_and_space_insensitively(upload: pd.DataFrame) -> None:
    renamed = upload.drop(columns="customer_id").rename(columns={"sku": " SKU ", "order_id": "Order_ID"})
    result = validate_order_lines(renamed, as_of=AS_OF)
    assert not result.rejected
    assert result.accepted["customer_id"].isna().all()
    assert len(result.accepted) == len(upload)


# ----------------------------------------------------------------------------------------------------
# Fault 5: negative-quantity burst; cancellations and returns
# ----------------------------------------------------------------------------------------------------


def test_negative_burst_is_quarantined_and_warned_without_removing_sales(upload: pd.DataFrame) -> None:
    block = np.arange(0, len(upload), 3)
    upload.loc[block, "quantity"] = "-" + upload.loc[block, "quantity"]
    result = validate_order_lines(upload, as_of=AS_OF)
    assert quarantined_rows(result.quarantined, ReasonCode.CANCELLATION) == set(block + 1)
    assert [w.code for w in result.warnings] == [IssueCode.NEGATIVE_QUANTITY_BURST]
    assert len(result.accepted) == len(upload) - block.size


def test_isolated_cancellation_removes_its_sale_and_a_return_stays_harmless() -> None:
    upload = pd.DataFrame(
        {
            "order_id": ["1", "2", "C1", "R9"],
            "sku": ["A", "B", "A", "B"],
            "ordered_at": [
                "2011-05-02T09:00:00",
                "2011-05-02T10:00:00",
                "2011-05-04T09:00:00",
                "2011-05-05T09:00:00",
            ],
            "quantity": ["6", "2", "-6", "-1"],
            "unit_price": ["1.5", "3", "1.5", "3"],
            "customer_id": ["c1", "c2", "c1", "c2"],
        }
    )
    result = validate_order_lines(upload, as_of=AS_OF)
    assert quarantined_rows(result.quarantined, ReasonCode.CANCELLATION) == {1, 3, 4}
    assert result.accepted["order_id"].tolist() == ["2"]
    assert result.warnings == []


def _two_sales_and_a_cancellation(copies: int) -> pd.DataFrame:
    n = 2 + copies
    return pd.DataFrame(
        {
            "order_id": ["1", "2", *["C1"] * copies],
            "sku": ["A"] * n,
            "ordered_at": ["2011-05-02T09:00:00", "2011-05-03T09:00:00", *["2011-05-04T09:00:00"] * copies],
            "quantity": ["6", "6", *["-6"] * copies],
            "unit_price": ["1.5"] * n,
            "customer_id": ["c1"] * n,
        }
    )


def test_a_duplicated_cancellation_line_removes_only_one_sale() -> None:
    # The duplicated-invoice fault applied to a cancellation must not cancel a second, genuine sale.
    result = validate_order_lines(_two_sales_and_a_cancellation(copies=2), as_of=AS_OF)
    assert quarantined_rows(result.quarantined, ReasonCode.CANCELLATION) == {2, 3, 4}
    assert result.accepted["order_id"].tolist() == ["1"]


def test_a_cancellation_already_ingested_removes_no_sale() -> None:
    earlier = pd.DataFrame(
        {
            "order_id": ["C1"],
            "sku": ["A"],
            "ordered_at": [pd.Timestamp("2011-05-04T09:00:00")],
            "quantity": [-6.0],
            "unit_price": [1.5],
            "customer_id": ["c1"],
        }
    )
    reference = IngestReference.from_order_lines(earlier)
    result = validate_order_lines(_two_sales_and_a_cancellation(copies=1), as_of=AS_OF, reference=reference)
    assert quarantined_rows(result.quarantined, ReasonCode.CANCELLATION) == {3}
    assert result.accepted["order_id"].tolist() == ["1", "2"]


# ----------------------------------------------------------------------------------------------------
# Row-level reasons, row numbers and limits
# ----------------------------------------------------------------------------------------------------


def test_row_reasons_keep_original_row_numbers_and_cells() -> None:
    upload = pd.DataFrame(
        {
            "order_id": ["1", "2", "3", "4", "5", "6", "7", "8", "9", "10"],
            "sku": ["A", "", "A", "A", "A", "A", "POST", "A", "gift_0001_10", "A"],
            "ordered_at": [
                "2011-05-02T09:00:00",
                "2011-05-02T09:00:00",
                "02/05/2011 09:00",
                "2011-05-02",
                "2011-05-02",
                "2011-05-02",
                "2011-05-02",
                "2011-05-02T09:00:00+02:00",
                "2011-05-02",
                "2011-05-02",
            ],
            "quantity": ["1", "1", "1", "1,000", "0", "1", "1", "1", "1", "inf"],
            "unit_price": ["1", "oops", "1", "1", "1", "-2", "5", "1", "10", "1"],
        }
    )
    result = validate_order_lines(upload, as_of=AS_OF)
    reasons = dict(zip(result.quarantined["row_number"], result.quarantined["reason_code"], strict=True))
    assert reasons == {
        2: "missing_value",  # missing sku wins over the unparseable price
        3: "bad_date",
        4: "bad_number",
        5: "bad_number",
        6: "non_positive_price",
        7: "non_product_code",
        9: "non_product_code",
        10: "bad_number",
    }
    assert (
        result.quarantined.loc[result.quarantined["row_number"] == 3, "ordered_at"].item()
        == "02/05/2011 09:00"
    )
    assert result.accepted["ordered_at"].tolist() == [
        pd.Timestamp("2011-05-02 09:00"),
        pd.Timestamp("2011-05-02 07:00"),
    ]
    report = json.loads(json.dumps(result.to_report()))
    assert report["rows_quarantined"] == 8
    assert report["quarantine_reasons"]["bad_number"] == 3


def test_quantities_and_prices_above_the_magnitude_bound_are_bad_numbers() -> None:
    # Two accepted 1e308 lines in one SKU-week overflowed the demand rebuild's float sum for good.
    upload = pd.DataFrame(
        {
            "order_id": ["1", "2", "3", "4", "5", "6"],
            "sku": ["A"] * 6,
            "ordered_at": [f"2011-05-0{day}" for day in (2, 3, 3, 4, 4, 5)],
            "quantity": ["1e308", "3", "-1e308", str(MAX_LINE_VALUE), "2", str(MAX_LINE_VALUE + 1)],
            "unit_price": ["2.5", "1e308", "2.5", "2.5", str(MAX_LINE_VALUE), "2.5"],
        }
    )
    result = validate_order_lines(upload, as_of=AS_OF)
    assert quarantined_rows(result.quarantined, ReasonCode.BAD_NUMBER) == {1, 2, 3, 6}
    assert result.accepted["order_id"].tolist() == ["4", "5"]  # the bound itself is accepted


@pytest.mark.parametrize(
    ("limits", "code"),
    [
        (Limits(max_rows=10), IssueCode.TOO_MANY_ROWS),
        (Limits(max_columns=5), IssueCode.TOO_MANY_COLUMNS),
        (Limits(max_cell_length=5), IssueCode.CELL_TOO_LONG),
    ],
)
def test_limits_reject_the_file(upload: pd.DataFrame, limits: Limits, code: IssueCode) -> None:
    result = validate_order_lines(upload, limits=limits, as_of=AS_OF)
    assert [e.code for e in result.errors] == [code]


def test_limits_must_be_positive() -> None:
    with pytest.raises(ValueError, match="positive"):
        Limits(max_rows=0)


def test_all_five_fault_types_are_caught_together(upload: pd.DataFrame) -> None:
    """H5 in miniature: every injected faulty row is quarantined, and drift rejects the file."""
    faulty: dict[ReasonCode, set[int]] = {}
    scale_rows = np.arange(400, 480)
    upload.loc[scale_rows, "quantity"] = (upload.loc[scale_rows, "quantity"].astype(float) * 1000).map(
        "{:g}".format
    )
    faulty[ReasonCode.UNIT_SCALE_JUMP] = set(scale_rows + 1)
    shift_rows = np.arange(700, 800)  # mid 2010, so +365 days stays before as_of
    shift(upload, shift_rows, pd.Timedelta(days=365))
    faulty[ReasonCode.DATE_SHIFT_SUSPECTED] = set(shift_rows + 1)
    negative_rows = np.arange(2000, 2030)
    upload.loc[negative_rows, "quantity"] = "-" + upload.loc[negative_rows, "quantity"]
    faulty[ReasonCode.CANCELLATION] = set(negative_rows + 1)
    with_dupes = pd.concat([upload, upload.iloc[100:150]], ignore_index=True)
    faulty[ReasonCode.DUPLICATE_LINE] = set(range(len(upload) + 1, len(upload) + 51))

    result = validate_order_lines(with_dupes, as_of=AS_OF)
    for code, rows in faulty.items():
        assert rows <= quarantined_rows(result.quarantined, code), code
    injected = set().union(*faulty.values())
    collateral = set(result.quarantined["row_number"]) - injected
    # Cancellation matching may remove a genuine earlier sale for a negative row; nothing else is touched.
    assert collateral <= quarantined_rows(result.quarantined, ReasonCode.CANCELLATION)
    assert len(collateral) <= len(negative_rows)
    assert validate_order_lines(with_dupes.rename(columns={"unit_price": "price"}), as_of=AS_OF).rejected


# ----------------------------------------------------------------------------------------------------
# Products and inventory
# ----------------------------------------------------------------------------------------------------


def test_products_validation() -> None:
    upload = pd.DataFrame(
        {
            "sku": ["A", "B", "C", "D", "E", "A", "", "POST", "F"],
            "description": ["a", "b", "c", "d", "e", "dup", "x", "postage", ""],
            "unit_cost": ["1.2", "", "x", "1", "0", "1", "1", "1", "2"],
            "unit_price": ["2", "3", "2", "2", "2", "2", "2", "2", "4"],
            "moq": ["1", "", "1", "2.5", "1", "1", "1", "1", "12"],
            "case_pack": ["6", "", "6", "6", "6", "6", "6", "6", "24"],
            "lead_time_mean_weeks": ["2", "", "2", "2", "2", "2", "2", "2", "60"],
            "lead_time_cv": ["0.3", "", "0.3", "0.3", "0.3", "0.3", "0.3", "0.3", "0.2"],
        }
    )
    result = validate_products(upload)
    reasons = dict(zip(result.quarantined["row_number"], result.quarantined["reason_code"], strict=True))
    assert reasons == {
        3: "bad_number",
        4: "bad_number",
        5: "non_positive_price",
        6: "duplicate_line",
        7: "missing_value",
        8: "non_product_code",
        9: "bad_number",
    }
    accepted = result.accepted.set_index("sku")
    assert accepted.index.tolist() == ["A", "B"]
    assert accepted.loc["A", "moq"] == 1
    assert str(accepted["moq"].dtype) == "Int64"
    assert pd.isna(accepted.loc["B", "unit_cost"])
    assert pd.isna(accepted.loc["B", "case_pack"])


def test_products_moq_and_case_pack_are_bounded_like_the_product_patch() -> None:
    upload = pd.DataFrame(
        {
            "sku": ["A", "B", "C"],
            "moq": ["1000000", "1000001", "1"],
            "case_pack": ["1000000", "1", "3000000000"],
        }
    )
    result = validate_products(upload)
    reasons = dict(zip(result.quarantined["row_number"], result.quarantined["reason_code"], strict=True))
    assert reasons == {2: "bad_number", 3: "bad_number"}
    assert result.accepted["sku"].tolist() == ["A"]
    assert result.accepted["moq"].tolist() == [1_000_000]


def test_products_schema_drift_rejects() -> None:
    result = validate_products(pd.DataFrame({"sku": ["A"], "colour": ["red"]}))
    assert [e.code for e in result.errors] == [IssueCode.UNEXPECTED_COLUMNS]


def test_inventory_validation() -> None:
    upload = pd.DataFrame(
        {
            "sku": ["A", "B", "A", "C", "D", "E", "F"],
            "as_of": [
                "2011-11-28",
                "2011-11-28T15:30:00",
                "2011-11-28",
                "2012-06-01",
                "28/11/2011",
                "2011-11-28",
                "",
            ],
            "on_hand": ["10", "0", "11", "5", "5", "-3", "1"],
            "on_order": ["", "4", "", "", "", "", ""],
        }
    )
    result = validate_inventory(upload, as_of=AS_OF)
    reasons = dict(zip(result.quarantined["row_number"], result.quarantined["reason_code"], strict=True))
    assert reasons == {
        3: "duplicate_line",
        4: "future_date",
        5: "bad_date",
        6: "bad_number",
        7: "missing_value",
    }
    accepted = result.accepted.set_index("sku")
    assert accepted["as_of"].tolist() == [pd.Timestamp("2011-11-28")] * 2
    assert accepted["on_order"].tolist() == [0.0, 4.0]


def test_inventory_requires_on_hand() -> None:
    result = validate_inventory(pd.DataFrame({"sku": ["A"], "as_of": ["2011-11-28"]}), as_of=AS_OF)
    assert [e.code for e in result.errors] == [IssueCode.MISSING_COLUMNS]
