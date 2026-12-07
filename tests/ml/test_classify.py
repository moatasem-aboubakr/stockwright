"""Syntetos-Boylan classification and the pre-registered SKU filter (PREREGISTRATION §2.2)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest

from stockwright.ml.data.classify import classify, sb_class, sku_filter

from .conftest import Calendar


@pytest.mark.parametrize(
    ("y", "expected"),
    [
        # ADI = 1, sizes 10, 12, 11, 9: CV² = 1.25 / 10.5² ≈ 0.011
        ([10, 12, 11, 9], "smooth"),
        # ADI = 1, sizes 1, 20, 1, 20: CV² = 90.25 / 10.5² ≈ 0.82
        ([1, 20, 1, 20], "erratic"),
        # ADI = 6 / 2 = 3, sizes 5, 5: CV² = 0
        ([0, 5, 0, 0, 5, 0], "intermittent"),
        # ADI = 3, sizes 1, 30: CV² = 210.25 / 15.5² ≈ 0.875
        ([0, 1, 0, 0, 30, 0], "lumpy"),
    ],
)
def test_sb_class_hand_examples(y: list[float], expected: str) -> None:
    assert sb_class(np.array(y, dtype=float)) == expected


def test_sb_class_cutoffs_are_inclusive_on_the_upper_side() -> None:
    # 33 periods, 25 positive: ADI = 1.32 exactly -> intermittent side.
    y = np.r_[np.full(25, 4.0), np.zeros(8)]
    assert sb_class(y) == "intermittent"
    # Sizes a, b with CV² = ((a - b) / (a + b))² = 0.49 exactly: a = 17, b = 3 gives (14/20)² = 0.49.
    assert sb_class(np.array([17.0, 3.0])) == "erratic"
    assert sb_class(np.r_[17.0, 3.0, np.zeros(2)]) == "lumpy"  # same sizes, ADI = 2


@pytest.mark.parametrize("y", [np.zeros(5), np.array([1.0, -1.0]), np.array([1.0, np.nan]), np.ones((2, 2))])
def test_sb_class_rejects_undefined_input(y: np.ndarray) -> None:
    with pytest.raises(ValueError, match=r"undefined|non-negative"):
        sb_class(y)


def demand_frame(series: dict[str, list[float]], start: str = "2010-01-04") -> pd.DataFrame:
    rows = []
    for sku, values in series.items():
        weeks = pd.date_range(start, periods=len(values), freq="7D")
        rows.append(pd.DataFrame({"sku": sku, "week": weeks, "y": values, "price": 1.0, "closed": False}))
    frame = pd.concat(rows, ignore_index=True)
    frame["week"] = frame["week"].astype("datetime64[ns]")
    return frame


def test_classify_matches_sb_class_and_ignores_the_future() -> None:
    demand = demand_frame(
        {"A": [10, 12, 11, 9, 0, 0, 0, 500], "B": [0, 0, 0, 0, 0, 0, 3, 3], "C": [0, 2, 0, 0, 7, 1, 0, 0]}
    )
    cutoff = pd.Timestamp("2010-01-25")  # fourth week
    classes = classify(demand, cutoff)
    assert classes.to_dict() == {"A": "smooth", "C": "intermittent"}  # B has no sale by the cutoff
    assert classes.to_dict()["C"] == sb_class(np.array([0, 2, 0, 0.0]))
    changed = demand.copy()
    changed.loc[changed["week"] > cutoff, "y"] = 1000.0
    pd.testing.assert_series_equal(classify(changed, cutoff), classes)


def test_classify_on_the_shared_panel(
    demand: pd.DataFrame, calendar: Calendar, sku_profiles: pd.DataFrame
) -> None:
    classes = classify(demand, calendar.first_origin)
    assert set(classes) <= {"smooth", "erratic", "intermittent", "lumpy"}
    assert classes.index.is_unique
    for sku, cls in classes.items():
        series = demand.loc[
            (demand["sku"] == sku) & (demand["week"] <= calendar.first_origin), "y"
        ].to_numpy()
        assert cls == sb_class(series)
    # The generator's profiles are separable enough that the class agrees with them for most SKUs.
    agreement = (classes == sku_profiles["profile"].reindex(classes.index)).mean()
    assert agreement >= 0.75


def test_sku_filter_boundaries() -> None:
    cutoff = pd.Timestamp("2011-04-25")
    first_ok = cutoff - pd.Timedelta(weeks=52)

    def series(start: pd.Timestamp, positives: int) -> pd.DataFrame:
        weeks = pd.date_range(start, cutoff + pd.Timedelta(weeks=4), freq="7D")
        y = np.zeros(len(weeks))
        y[0] = 1.0  # the first sale, then positives - 1 more spread before the cutoff
        y[np.linspace(1, 40, positives - 1).astype(int)] = 2.0
        return pd.DataFrame({"week": weeks, "y": y, "price": 1.0, "closed": False})

    frames = {
        "exact_52": series(first_ok, 12),
        "only_51": series(first_ok + pd.Timedelta(weeks=1), 12),
        "eleven_nonzero": series(first_ok, 11),
    }
    demand = pd.concat([f.assign(sku=k) for k, f in frames.items()], ignore_index=True)
    assert sku_filter(demand, cutoff) == ["exact_52"]
    assert sku_filter(demand, cutoff, min_history_weeks=51, min_nonzero_weeks=11) == [
        "eleven_nonzero",
        "exact_52",
        "only_51",
    ]


def test_sku_filter_ignores_weeks_after_the_cutoff() -> None:
    cutoff = pd.Timestamp("2011-04-25")
    weeks = pd.date_range(cutoff - pd.Timedelta(weeks=60), periods=80, freq="7D")
    y = np.zeros(len(weeks))
    y[0] = 1.0
    y[weeks > cutoff] = 5.0  # plenty of sales, but only after the cutoff
    demand = pd.DataFrame({"sku": "late_bloomer", "week": weeks, "y": y, "price": 1.0, "closed": False})
    assert sku_filter(demand, cutoff) == []


def test_sku_filter_on_the_shared_panel_drops_late_starters(
    demand: pd.DataFrame, calendar: Calendar, sku_profiles: pd.DataFrame
) -> None:
    kept = sku_filter(demand, calendar.first_origin)
    late = sku_profiles.index[sku_profiles["first_week"] > calendar.first_origin - pd.Timedelta(weeks=52)]
    assert len(late) > 0
    assert not set(kept) & set(late)
    assert kept == sorted(kept)
