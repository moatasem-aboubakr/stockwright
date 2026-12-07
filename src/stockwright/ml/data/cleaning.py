"""Pre-registered cleaning of UCI Online Retail II into OrderLines (PREREGISTRATION §2.1).

Rules 1-5 and 7 remove rows and are counted one by one. Rule 6 (weekly aggregation, large orders kept) and
rule 8 (zero-filled series from the first sale) are applied by :func:`stockwright.ml.data.weekly.to_weekly`;
this module reports what they need: the number of large wholesale lines (flagged, not removed), the panel
bounds left after dropping the partial edge weeks, and the closure weeks that have no rows at all.

Input columns are those written by ``experiments/fetch_data.py``: invoice, stock_code, description, quantity,
invoice_date, price, customer_id, country.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Final

import numpy as np
import pandas as pd

from stockwright.ml.constants import week_floor
from stockwright.ml.data.cancellations import CANCELLATION_WINDOW, match_cancellations
from stockwright.ml.data.contracts import QualityThresholds

RAW_COLUMNS: Final[tuple[str, ...]] = (
    "invoice",
    "stock_code",
    "description",
    "quantity",
    "invoice_date",
    "price",
    "customer_id",
    "country",
)
PRODUCT_CODE_PATTERN: Final[str] = r"\d{5}[A-Za-z]{0,2}"
LARGE_ORDER_FACTOR: Final[float] = QualityThresholds().quantity_outlier_factor
_WEEK: Final = pd.Timedelta(weeks=1)


@dataclass(frozen=True)
class CleaningReport:
    """Rows removed by each rule, in the order the rules ran, plus what rules 6-8 need downstream."""

    rows: list[tuple[str, int]]
    input_rows: int
    output_rows: int
    matched_cancellations: int
    unmatched_cancellations: int
    large_order_lines: int
    """Rule 6: kept lines at least ``LARGE_ORDER_FACTOR`` times their SKU's median line quantity."""
    panel_start: pd.Timestamp
    panel_end: pd.Timestamp
    closed_weeks: list[pd.Timestamp] = field(default_factory=list)
    """Weeks inside the panel without a single raw row (rule 7: known closures, kept as zero demand)."""

    def removed(self, rule: str) -> int:
        return dict(self.rows)[rule]

    def to_dict(self) -> dict[str, object]:
        return {
            "rows": [{"rule": rule, "removed": n} for rule, n in self.rows],
            "input_rows": self.input_rows,
            "output_rows": self.output_rows,
            "matched_cancellations": self.matched_cancellations,
            "unmatched_cancellations": self.unmatched_cancellations,
            "large_order_lines": self.large_order_lines,
            "panel_start": self.panel_start.date().isoformat(),
            "panel_end": self.panel_end.date().isoformat(),
            "closed_weeks": [w.date().isoformat() for w in self.closed_weeks],
        }


def _text(series: pd.Series) -> pd.Series:
    return series.astype("string")


def _flag(values: pd.Series) -> np.ndarray:
    """Nullable boolean result of a string predicate, with missing values as False."""
    return values.fillna(False).to_numpy(dtype=bool)


def _customer_key(customer: pd.Series) -> pd.Series:
    if pd.api.types.is_numeric_dtype(customer):
        customer = customer.astype("Int64")
    return customer.astype("string")


def clean_online_retail(raw: pd.DataFrame) -> tuple[pd.DataFrame, CleaningReport]:
    """Apply the pre-registered rules in order; return OrderLines and the per-rule report.

    Rule 4 detail: a cancellation is a line whose invoice starts with ``C``; only those with a negative
    quantity and a customer id are matched (one-to-one, most recent eligible sale within 30 days, see
    :mod:`stockwright.ml.data.cancellations`). A sale is any remaining line with a positive quantity.

    Rule 7 detail: the extract's first and last calendar weeks are dropped when the first/last timestamp does
    not cover them completely, which is what makes them partial.
    """
    missing = [c for c in RAW_COLUMNS if c not in raw.columns]
    if missing:
        raise ValueError(f"raw frame lacks columns {missing}")
    for column in ("invoice", "stock_code", "quantity", "invoice_date", "price"):
        if raw[column].isna().any():
            raise ValueError(f"raw column {column!r} has missing values")

    frame = raw.loc[:, list(RAW_COLUMNS)].reset_index(drop=True)
    frame["invoice"] = _text(frame["invoice"]).str.strip()
    frame["stock_code"] = _text(frame["stock_code"]).str.strip()
    frame["invoice_date"] = pd.to_datetime(frame["invoice_date"]).astype("datetime64[ns]")
    removed: list[tuple[str, int]] = []

    def drop(rule: str, mask: np.ndarray) -> None:
        nonlocal frame
        removed.append((rule, int(mask.sum())))
        frame = frame.loc[~mask].reset_index(drop=True)

    # Rule 1: A... (bad-debt adjustment) and any other letter-prefixed invoice except cancellations.
    drop("1_letter_invoice_not_cancellation", _flag(frame["invoice"].str.match(r"[A-BD-Za-z]")))

    # Rule 2: anything that is not a product code (postage, fees, manual lines, vouchers, tests).
    drop("2_non_product_stock_code", ~_flag(frame["stock_code"].str.fullmatch(PRODUCT_CODE_PATTERN)))

    # Rule 3: exact duplicate lines across all eight columns.
    drop("3_exact_duplicate", frame.duplicated(keep="first").to_numpy())

    # Rule 4: cancellation matching, then every cancellation line goes.
    is_cancellation = _flag(frame["invoice"].str.startswith("C"))
    quantity = frame["quantity"].to_numpy(dtype=np.float64)
    match = match_cancellations(
        customer=_customer_key(frame["customer_id"]),
        sku=frame["stock_code"],
        quantity=frame["quantity"],
        timestamp=frame["invoice_date"],
        is_sale=~is_cancellation & (quantity > 0),
        is_cancellation=is_cancellation & (quantity < 0),
        window=CANCELLATION_WINDOW,
    )
    unmatched = int((is_cancellation & (quantity < 0)).sum()) - match.n_matched
    drop("4a_sale_removed_by_cancellation", match.sale_removed)
    drop("4b_cancellation_line", _flag(frame["invoice"].str.startswith("C")))

    # Rule 5: what is left with a non-positive quantity or price (NaN fails the comparison and goes too).
    positive = (frame["quantity"].to_numpy(dtype=np.float64) > 0) & (
        frame["price"].to_numpy(dtype=np.float64) > 0
    )
    drop("5_non_positive_quantity_or_price", ~positive)

    # Rule 7: partial first and last weeks of the extract; closures are weeks with no raw rows at all.
    raw_dates = pd.to_datetime(raw["invoice_date"]).astype("datetime64[ns]")
    first, last = raw_dates.min(), raw_dates.max()
    first_week = pd.Timestamp(first).to_period("W-SUN").start_time
    last_week = pd.Timestamp(last).to_period("W-SUN").start_time
    panel_start = first_week + _WEEK if first > first_week else first_week
    panel_end = last_week - _WEEK if last < last_week + _WEEK - pd.Timedelta(minutes=1) else last_week
    if panel_end < panel_start:
        raise ValueError("the extract does not contain a single complete week")
    line_weeks = week_floor(frame["invoice_date"])
    drop("7_partial_edge_week", np.asarray((line_weeks < panel_start) | (line_weeks > panel_end)))
    raw_weeks = set(pd.DatetimeIndex(week_floor(raw_dates).unique()))
    closed = [w for w in pd.date_range(panel_start, panel_end, freq="7D") if w not in raw_weeks]

    lines = pd.DataFrame(
        {
            "order_id": frame["invoice"].astype(str),
            "sku": frame["stock_code"].astype(str),
            "ordered_at": frame["invoice_date"],
            "quantity": frame["quantity"].to_numpy(dtype=np.float64),
            "unit_price": frame["price"].to_numpy(dtype=np.float64),
            "customer_id": _customer_key(frame["customer_id"]),
        }
    )
    sku_median = lines.groupby("sku")["quantity"].transform("median")
    large = int((lines["quantity"] >= LARGE_ORDER_FACTOR * sku_median).sum())
    report = CleaningReport(
        rows=removed,
        input_rows=len(raw),
        output_rows=len(lines),
        matched_cancellations=match.n_matched,
        unmatched_cancellations=unmatched,
        large_order_lines=large,
        panel_start=pd.Timestamp(panel_start),
        panel_end=pd.Timestamp(panel_end),
        closed_weeks=closed,
    )
    return lines, report
