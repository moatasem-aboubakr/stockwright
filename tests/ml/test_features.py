"""Feature builder: hand-computed values, training/serving consistency and panel validation."""

from __future__ import annotations

from collections.abc import Callable

import numpy as np
import pandas as pd
import pytest

from stockwright.ml.constants import DEMAND_CLASSES
from stockwright.ml.data.classify import classify
from stockwright.ml.features import (
    FEATURE_COLUMNS,
    closure_flags,
    prediction_rows,
    require_dense_panel,
    training_rows,
)

START = pd.Timestamp("2010-01-04")


def _series(y: list[float], sku: str = "A", start: pd.Timestamp = START, price: float = 2.0) -> pd.DataFrame:
    values = np.asarray(y, dtype=float)
    return pd.DataFrame(
        {
            "sku": sku,
            "week": pd.date_range(start, periods=len(values), freq="7D"),
            "y": values,
            "price": np.where(values > 0, price, np.nan),
            "closed": False,
        }
    )


def _row(rows: pd.DataFrame, sku: str, h: int) -> pd.Series:
    match = rows.loc[(rows["sku"] == sku) & (rows["h"] == h)]
    assert len(match) == 1
    return match.iloc[0]


def test_origin_features_match_hand_computation() -> None:
    y = [float(v) for v in range(1, 61)]  # 60 weeks: 1, 2, ..., 60
    y[-3:] = [0.0, 0.0, 0.0]  # last three weeks without a sale
    demand = _series(y)
    origin = demand["week"].iloc[-1]
    row = _row(prediction_rows(demand, origin, 8), "A", 1)

    assert [row[f"lag_{k}"] for k in range(1, 9)] == [0, 0, 0, 57, 56, 55, 54, 53]
    assert row["mean_4"] == pytest.approx(57 / 4)
    assert row["std_4"] == pytest.approx(np.std([57, 0, 0, 0], ddof=1))
    assert row["max_4"] == 57
    last26 = np.asarray(y[-26:])
    assert row["mean_26"] == pytest.approx(last26.mean())
    assert row["max_52"] == 57
    assert row["zero_share_26"] == pytest.approx(3 / 26)
    assert row["weeks_since_sale"] == 3
    assert row["target_scale"] == pytest.approx(last26.mean())
    assert row["log_scale"] == pytest.approx(np.log(last26.mean()))
    # Target week = origin + 1 = series index 60; 52 weeks earlier is index 8 (value 9), neighbours 8 and 10.
    assert row["seasonal_52"] == 9
    assert row["seasonal_52_nbhd"] == pytest.approx(9.0)
    h8 = _row(prediction_rows(demand, origin, 8), "A", 8)
    assert h8["seasonal_52"] == 16
    assert h8["seasonal_52_nbhd"] == pytest.approx((15 + 16 + 17) / 3)


def test_short_history_gives_nan_lags_and_partial_windows() -> None:
    demand = _series([4.0, 0.0, 2.0])
    row = _row(prediction_rows(demand, demand["week"].iloc[-1], 2), "A", 1)
    assert [row[f"lag_{k}"] for k in (1, 2, 3)] == [2, 0, 4]
    assert np.isnan(row["lag_4"])
    assert np.isnan(row["lag_8"])
    assert row["mean_52"] == pytest.approx(2.0)  # mean over the 3 available weeks
    assert np.isnan(row["seasonal_52"])
    assert np.isnan(row["seasonal_52_nbhd"])
    assert row["weeks_since_sale"] == 0


def test_target_scale_falls_back_to_history_mean_without_recent_sales() -> None:
    y = [10.0] * 4 + [0.0] * 30
    demand = _series(y)
    row = _row(prediction_rows(demand, demand["week"].iloc[-1], 1), "A", 1)
    assert row["mean_26"] == 0
    assert row["target_scale"] == pytest.approx(40 / 34)
    assert row["weeks_since_sale"] == 30


def test_price_ratio_uses_last_known_price_over_26_week_median() -> None:
    demand = _series([1.0] * 30)
    demand["price"] = 2.0
    demand.loc[demand.index[-1], "price"] = 3.0
    demand.loc[demand.index[-2], "price"] = np.nan  # a week without a sale has no price
    row = _row(prediction_rows(demand, demand["week"].iloc[-1], 1), "A", 1)
    assert row["price_ratio"] == pytest.approx(3.0 / 2.0)

    no_recent_price = _series([1.0] + [0.0] * 30)
    row = _row(prediction_rows(no_recent_price, no_recent_price["week"].iloc[-1], 1), "A", 1)
    assert np.isnan(row["price_ratio"])


def test_calendar_features_of_the_target_week() -> None:
    demand = _series([1.0] * 60, start=pd.Timestamp("2009-12-07"))
    origin = pd.Timestamp("2010-12-13")
    rows = prediction_rows(demand, origin, 3)
    assert list(rows["week"]) == [
        pd.Timestamp("2010-12-20"),
        pd.Timestamp("2010-12-27"),
        pd.Timestamp("2011-01-03"),
    ]
    # 2010-12-25 is in the week of 2010-12-20; after it, the next Christmas week starts 2011-12-19.
    assert list(rows["weeks_to_christmas"]) == [0, 51, 50]
    assert list(rows["week_of_year"]) == [51, 52, 1]


def test_closure_projection_needs_an_observed_closure_by_the_origin() -> None:
    closed = [pd.Timestamp("2009-12-28")]  # the week containing 1 January 2010
    targets = np.array(["2010-12-27", "2010-12-20", "2009-12-28"], dtype="datetime64[ns]")
    origins = np.array(["2010-12-20", "2010-12-13", "2009-12-21"], dtype="datetime64[ns]")
    assert list(closure_flags(closed, targets, origins)) == [True, False, False]
    # A shop closing the week before the New Year week projects to the same offset the next year.
    before = [pd.Timestamp("2009-12-21")]
    targets = np.array(["2010-12-20", "2010-12-27"], dtype="datetime64[ns]")
    origins = np.array(["2010-12-13", "2010-12-13"], dtype="datetime64[ns]")
    assert list(closure_flags(before, targets, origins)) == [True, False]
    assert not closure_flags([], targets, origins).any()


def test_closed_feature_in_training_rows_follows_the_fixture_calendar(demand: pd.DataFrame) -> None:
    rows = training_rows(demand, pd.Timestamp("2011-04-25"), 8)
    flagged = rows.loc[rows["closed"] == 1]
    assert set(flagged["week"]) == {pd.Timestamp("2010-12-27")}
    # The first closure (2009-12-28) was never observed before an origin, so it is not flagged.
    assert (rows.loc[rows["week"] == pd.Timestamp("2009-12-28"), "closed"] == 0).all()


def test_class_feature_matches_classify(demand: pd.DataFrame) -> None:
    origin = pd.Timestamp("2011-04-25")
    rows = prediction_rows(demand, origin, 1)
    expected = classify(demand, origin).map({c: float(i) for i, c in enumerate(DEMAND_CLASSES)})
    assert dict(zip(rows["sku"], rows["cls"], strict=True)) == expected.to_dict()


def test_training_rows_cover_every_observed_target(demand: pd.DataFrame) -> None:
    cutoff = pd.Timestamp("2011-04-25")
    horizon = 8
    rows = training_rows(demand, cutoff, horizon)
    assert (rows["week"] <= cutoff).all()
    assert ((rows["week"] - rows["origin"]) == rows["h"] * pd.Timedelta(weeks=1)).all()
    weeks_per_sku = demand.loc[demand["week"] <= cutoff].groupby("sku").size()
    expected = sum(max(n - h, 0) for n in weeks_per_sku for h in range(1, horizon + 1))
    assert len(rows) == expected
    actual = demand.set_index(["sku", "week"])["y"]
    looked_up = actual.reindex(pd.MultiIndex.from_frame(rows[["sku", "week"]])).to_numpy()
    np.testing.assert_array_equal(rows["y"].to_numpy(), looked_up)
    np.testing.assert_allclose(rows["target"], rows["y"] / rows["target_scale"])
    assert (rows["target_scale"] > 0).all()


def test_training_and_prediction_rows_agree_at_a_past_origin(demand: pd.DataFrame) -> None:
    """Training-serving consistency: a training row equals the prediction row built at its origin."""
    cutoff, origin = pd.Timestamp("2011-04-25"), pd.Timestamp("2011-02-28")
    train = training_rows(demand, cutoff, 8)
    train = train.loc[train["origin"] == origin].reset_index(drop=True)
    serve = prediction_rows(demand, origin, 8)
    columns = ["sku", "origin", "week", *FEATURE_COLUMNS, "target_scale"]
    pd.testing.assert_frame_equal(train[columns], serve[columns])


def test_prediction_rows_skip_skus_that_start_after_the_origin() -> None:
    demand = pd.concat(
        [_series([1.0] * 10, "A"), _series([2.0] * 3, "B", start=START + pd.Timedelta(weeks=7))]
    )
    origin = START + pd.Timedelta(weeks=5)
    rows = prediction_rows(demand, origin, 2)
    assert set(rows["sku"]) == {"A"}
    empty = prediction_rows(demand, START - pd.Timedelta(weeks=1), 2)
    assert empty.empty
    assert list(empty.columns) == list(rows.columns)


@pytest.mark.parametrize("horizon", [0, 52])
def test_horizon_must_keep_seasonal_features_before_the_origin(horizon: int) -> None:
    demand = _series([1.0] * 10)
    with pytest.raises(ValueError, match="horizon"):
        prediction_rows(demand, demand["week"].iloc[-1], horizon)


@pytest.mark.parametrize(
    ("mutate", "message"),
    [
        (lambda d: d.drop(index=3), "consecutive"),
        (lambda d: pd.concat([d, d.iloc[[2]]]), "consecutive"),
        (lambda d: d.assign(week=d["week"] + pd.Timedelta(days=1)), "Mondays"),
        (lambda d: d.assign(y=d["y"].where(d.index != 2, -1.0)), "non-negative"),
        (lambda d: d.drop(columns="closed"), "missing columns"),
    ],
)
def test_panel_validation_rejects_broken_frames(
    mutate: Callable[[pd.DataFrame], pd.DataFrame], message: str
) -> None:
    demand = _series([1.0] * 8)
    with pytest.raises(ValueError, match=message):
        require_dense_panel(mutate(demand))


def test_require_dense_panel_sorts_without_mutating_input() -> None:
    demand = pd.concat([_series([1.0] * 3, "B"), _series([2.0] * 3, "A")]).iloc[::-1]
    before = demand.copy()
    out = require_dense_panel(demand)
    assert list(out["sku"]) == ["A"] * 3 + ["B"] * 3
    assert all(group["week"].is_monotonic_increasing for _, group in out.groupby("sku"))
    pd.testing.assert_frame_equal(demand, before)
