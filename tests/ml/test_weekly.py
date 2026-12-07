"""Weekly aggregation into the Demand frame (ARCHITECTURE §3.2; PREREGISTRATION §2.1 rules 6-8)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from stockwright.ml.constants import DEMAND_COLUMNS
from stockwright.ml.data.weekly import to_weekly

from .conftest import Calendar


def lines_frame(rows: list[tuple[str, str, float, float]]) -> pd.DataFrame:
    frame = pd.DataFrame(rows, columns=["sku", "ordered_at", "quantity", "unit_price"])
    frame.insert(0, "order_id", [str(i) for i in range(len(frame))])
    frame["ordered_at"] = pd.to_datetime(frame["ordered_at"]).astype("datetime64[ns]")
    frame["customer_id"] = pd.array([pd.NA] * len(frame), dtype="string")
    return frame


def test_round_trip_reproduces_the_synthetic_panel(
    order_lines: pd.DataFrame, demand: pd.DataFrame, calendar: Calendar
) -> None:
    rebuilt = to_weekly(order_lines, panel_end=calendar.end, closures=calendar.closures)
    pd.testing.assert_frame_equal(rebuilt, demand)


def test_hand_example_sums_averages_and_zero_fills() -> None:
    lines = lines_frame(
        [
            ("A", "2010-01-05 10:00", 3, 2.0),  # Tuesday of week 2010-01-04
            ("A", "2010-01-10 23:59", 1, 4.0),  # Sunday, same week
            ("A", "2010-01-18 09:00", 2, 2.5),
            ("B", "2010-01-12 09:00", 5, 1.0),
        ]
    )
    demand = to_weekly(lines, panel_end=pd.Timestamp("2010-01-25"), closures={pd.Timestamp("2010-01-25")})
    assert list(demand.columns) == list(DEMAND_COLUMNS)
    a = demand.loc[demand["sku"] == "A"]
    assert a["week"].dt.strftime("%Y-%m-%d").tolist() == [
        "2010-01-04",
        "2010-01-11",
        "2010-01-18",
        "2010-01-25",
    ]
    assert a["y"].tolist() == [4.0, 0.0, 2.0, 0.0]
    np.testing.assert_allclose(a["price"], [3.0, np.nan, 2.5, np.nan])  # mean of line prices
    assert a["closed"].tolist() == [False, False, False, True]
    b = demand.loc[demand["sku"] == "B"]
    assert b["week"].min() == pd.Timestamp("2010-01-11")  # series starts at the first sale
    assert len(b) == 3


def test_panel_end_truncates_and_defaults_to_last_week() -> None:
    lines = lines_frame(
        [("A", "2010-01-05", 1, 1.0), ("A", "2010-02-03", 1, 1.0), ("B", "2010-02-02", 1, 1.0)]
    )
    truncated = to_weekly(lines, panel_end=pd.Timestamp("2010-01-25"))
    assert truncated["week"].max() == pd.Timestamp("2010-01-25")
    assert truncated["y"].sum() == 1.0
    assert set(truncated["sku"]) == {"A"}  # B's first sale is after the panel end
    default = to_weekly(lines)
    assert default["week"].max() == pd.Timestamp("2010-02-01")
    assert default.groupby("sku")["week"].max().eq(pd.Timestamp("2010-02-01")).all()


def test_invariants_on_the_shared_panel(order_lines: pd.DataFrame, calendar: Calendar) -> None:
    demand = to_weekly(order_lines, panel_end=calendar.end, closures=calendar.closures)
    assert not demand.duplicated(["sku", "week"]).any()
    assert (demand["y"] >= 0).all()
    assert (demand["week"].dt.day_of_week == 0).all()
    assert demand["week"].dtype == np.dtype("datetime64[ns]")
    assert demand["price"].isna().eq(demand["y"] == 0).all()
    steps = demand.groupby("sku")["week"].diff().dropna()
    assert steps.eq(pd.Timedelta(weeks=1)).all()
    assert demand.loc[demand["closed"], "week"].isin(calendar.closures).all()
    assert demand["y"].sum() == order_lines["quantity"].sum()


def test_empty_input_gives_an_empty_typed_frame() -> None:
    demand = to_weekly(lines_frame([]))
    assert demand.empty
    assert list(demand.columns) == list(DEMAND_COLUMNS)
    assert demand["week"].dtype == np.dtype("datetime64[ns]")


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"panel_end": pd.Timestamp("2010-01-27")}, "panel_end"),
        ({"closures": {pd.Timestamp("2010-01-26")}}, "closures"),
    ],
)
def test_rejects_non_monday_weeks(kwargs: dict[str, object], message: str) -> None:
    with pytest.raises(ValueError, match=message):
        to_weekly(lines_frame([("A", "2010-01-05", 1, 1.0)]), **kwargs)  # type: ignore[arg-type]


@pytest.mark.parametrize("quantity", [-1.0, 0.0, np.inf])
def test_rejects_unresolved_cancellations_and_bad_quantities(quantity: float) -> None:
    with pytest.raises(ValueError, match="positive, finite"):
        to_weekly(lines_frame([("A", "2010-01-05", 2, 1.0), ("A", "2010-01-06", quantity, 1.0)]))
