"""Conformal calibration: ranks, coverage on exchangeable data, normalisation by SKU scale, Mondrian
fallbacks, tracking, persistence."""

from __future__ import annotations

import json

import numpy as np
import pandas as pd
import pytest

from stockwright.ml.calibration import (
    CAL_SCALE_COLUMN,
    WINSOR_MULTIPLE,
    Calibrator,
    calibration_scale,
    conformal_offsets,
    conformal_ranks,
    normalising_scale,
)
from stockwright.ml.constants import INTERVALS, LEVELS, level_col, level_cols, quantile_matrix
from stockwright.ml.metrics import metric_scale


def _frame(
    point: np.ndarray,
    y: np.ndarray | None = None,
    *,
    cls: np.ndarray | str = "smooth",
    h: np.ndarray | int = 1,
    week: np.ndarray | pd.DatetimeIndex | None = None,
    levels: tuple[float, ...] = LEVELS,
    spread: float = 0.0,
    scale: np.ndarray | float = 1.0,
) -> pd.DataFrame:
    """Forecast-like frame: quantiles = point + spread * (τ - 0.5), with optional actuals and a SKU scale."""
    n = point.size
    frame = pd.DataFrame(
        {
            "sku": [f"S{i % 40}" for i in range(n)],
            "origin": pd.Timestamp("2011-01-03"),
            "h": np.broadcast_to(h, n).astype(np.int64),
            "week": week if week is not None else pd.Timestamp("2011-01-10"),
            "model": "m",
            "cls": np.broadcast_to(np.asarray(cls, dtype=object), n),
            CAL_SCALE_COLUMN: np.broadcast_to(np.asarray(scale, dtype=np.float64), n),
        }
    )
    for q in levels:
        frame[level_col(q)] = point + spread * (q - 0.5)
    if y is not None:
        frame["y"] = y
    return frame


def _coverage(frame: pd.DataFrame) -> dict[int, float]:
    y = frame["y"].to_numpy()
    return {
        width: float(np.mean((frame[level_col(lo)] <= y) & (y <= frame[level_col(hi)])))
        for width, (lo, hi) in INTERVALS.items()
    }


def _classes(frame: pd.DataFrame) -> dict[str, str]:
    return dict(zip(frame["sku"], frame["cls"], strict=False))


def _scales(frame: pd.DataFrame) -> dict[str, float]:
    return dict(zip(frame["sku"], frame[CAL_SCALE_COLUMN], strict=False))


# --------------------------------------------------------------------------------------------- ranks


def test_conformal_ranks_follow_the_contract() -> None:
    assert list(conformal_ranks(99, (0.1, 0.5, 0.9))) == [10, 50, 90]  # exact products: no rounding drift
    assert list(conformal_ranks(9, (0.25, 0.5, 0.75))) == [2, 5, 8]  # floor(2.5), ceil(5), ceil(7.5)
    assert list(conformal_ranks(10, (0.01, 0.99))) == [1, 10]  # clamped to [1, n]
    with pytest.raises(ValueError, match="at least one"):
        conformal_ranks(0, (0.5,))


def test_conformal_offsets_pick_the_ranked_residual_per_level() -> None:
    residuals = np.column_stack([np.arange(9.0, 0.0, -1.0), np.arange(1.0, 10.0) * 10])
    offsets = conformal_offsets(residuals, (0.25, 0.75))
    assert list(offsets) == [2.0, 80.0]  # rank 2 of 1..9, rank 8 of 10..90


# ------------------------------------------------------------------------------------------- coverage


@pytest.mark.parametrize("variant", ["global", "mondrian", "tracking"])
def test_point_forecast_reaches_nominal_coverage_on_exchangeable_data(variant: str) -> None:
    """Split conformal on iid residuals: P(y <= q + c_τ) ∈ [τ, τ + 1/(n+1)] (Lei et al., 2018, Thm 2.2)."""
    rng = np.random.default_rng(20261207)
    n_cal, n_test = 2_000, 40_000
    # Points of at least 8 keep the skewed noise (gamma - 6 >= -6) from producing negative demand.
    point_cal, point_test = rng.uniform(8, 50, n_cal), rng.uniform(8, 50, n_test)
    y_cal = point_cal + rng.gamma(2.0, 3.0, n_cal) - 6.0
    y_test = point_test + rng.gamma(2.0, 3.0, n_test) - 6.0
    weeks = pd.Timestamp("2011-01-10") + pd.to_timedelta(rng.integers(0, 8, n_cal), unit="W")
    calibration = _frame(point_cal, y_cal, week=weeks)
    test = _frame(point_test, y_test)

    calibrator = Calibrator(variant, min_bin_size=50).fit(calibration)  # type: ignore[arg-type]
    coverage = _coverage(calibrator.apply(test, _classes(test), _scales(test)))
    for width, (lo, hi) in INTERVALS.items():
        nominal = hi - lo
        # 4 SD of the test proportion, 4 SD of the coverage conditional on the calibration sample (each
        # endpoint's coverage is Beta-distributed, variance ≈ τ(1-τ)/n_cal) and the 1/(n+1) slack per side.
        test_sd = np.sqrt(nominal * (1 - nominal) / n_test)
        calibration_sd = np.sqrt((lo * (1 - lo) + hi * (1 - hi)) / n_cal)
        tolerance = 4 * test_sd + 4 * calibration_sd + 2 / (n_cal + 1)
        assert abs(coverage[width] - nominal) < tolerance, (variant, width, coverage[width])


def test_overconfident_quantile_model_is_widened_to_nominal() -> None:
    rng = np.random.default_rng(7)
    point = rng.uniform(10, 20, 3_000)
    y = point + rng.normal(0, 4.0, point.size)
    narrow = _frame(point, y, spread=1.0)  # quantiles barely spread around the mean
    calibration, test = narrow.iloc[:1_000], narrow.iloc[1_000:]
    raw = _coverage(test)
    calibrated = _coverage(Calibrator("global").fit(calibration).apply(test, _classes(test), _scales(test)))
    assert raw[80] < 0.3
    assert abs(calibrated[80] - 0.8) < 0.05
    assert abs(calibrated[95] - 0.95) < 0.03


def test_mondrian_calibrates_each_class_where_global_cannot() -> None:
    rng = np.random.default_rng(5)
    n = 4_000
    cls = np.where(rng.random(n) < 0.5, "smooth", "lumpy")
    noise = np.where(cls == "smooth", 1.0, 8.0) * rng.standard_normal(n)
    frame = _frame(np.full(n, 30.0), 30.0 + noise, cls=cls)
    frame["sku"] = [f"{c}{i}" for i, c in enumerate(cls)]
    calibration, test = frame.iloc[:2_000], frame.iloc[2_000:]
    for variant, expect_good in (("mondrian", True), ("global", False)):
        out = Calibrator(variant).fit(calibration).apply(test, _classes(test), _scales(test))  # type: ignore[arg-type]
        per_class = {c: _coverage(out.loc[out["cls"] == c])[80] for c in ("smooth", "lumpy")}
        good = all(abs(v - 0.8) < 0.05 for v in per_class.values())
        assert good is expect_good, (variant, per_class)


def test_point_model_calibration_is_the_empirical_residual_distribution() -> None:
    residuals = np.arange(-49.0, 50.0)  # 99 residuals
    point = np.full(residuals.size, 100.0)
    calibrator = Calibrator("global", levels=(0.1, 0.5, 0.9)).fit(
        _frame(point, point + residuals, levels=(0.1, 0.5, 0.9))
    )
    test = _frame(np.array([200.0]), levels=(0.1, 0.5, 0.9))
    out = calibrator.apply(test, {}, _scales(test))
    # Ranks floor(10) = 10, ceil(50) = 50, ceil(90) = 90 of -49..49.
    assert list(quantile_matrix(out, (0.1, 0.5, 0.9))[0]) == [200 - 40, 200 + 0, 200 + 40]


# ------------------------------------------------------------------------------------- normalisation


def _two_volume_bin(rng: np.random.Generator, n: int) -> pd.DataFrame:
    """One (lumpy, h=1) bin pooling 20 SKUs of scale 1 and 20 of scale 100 with the same skewed, spiky noise
    relative to their scale: y = scale * (3 + e), e = Gamma(0.5, 2) - 1, point forecast 3 * scale."""
    sku_scale = np.where(np.arange(40) < 20, 1.0, 100.0)
    which = rng.integers(0, 40, n)
    scale = sku_scale[which]
    frame = _frame(3.0 * scale, scale * (3.0 + rng.gamma(0.5, 2.0, n) - 1.0), cls="lumpy", scale=scale)
    frame["sku"] = [f"{'low' if s == 1.0 else 'high'}{k}" for s, k in zip(scale, which, strict=True)]
    return frame


def test_offsets_scale_with_each_skus_volume_so_a_pooled_bin_covers_both() -> None:
    """Regression: offsets fitted in demand units over a bin that pools SKUs of very different volume gave a
    SKU selling ~3 units a week the residual quantiles of SKUs selling hundreds (orders 10-18x too large) and
    gave the high-volume SKUs too narrow intervals. Normalised offsets cover each volume group at nominal."""
    rng = np.random.default_rng(20261207)
    calibration, test = _two_volume_bin(rng, 4_000), _two_volume_bin(rng, 20_000)
    out = Calibrator("mondrian", min_bin_size=50).fit(calibration).apply(test, _classes(test), _scales(test))
    y = out["y"].to_numpy()
    for group in ("low", "high"):
        rows = out["sku"].str.startswith(group).to_numpy()
        coverage = _coverage(out.loc[rows])
        assert abs(coverage[80] - 0.80) < 0.03, (group, coverage)
        assert abs(coverage[95] - 0.95) < 0.02, (group, coverage)
        below_99 = float(np.mean(y[rows] <= out.loc[rows, level_col(0.99)].to_numpy()))
        assert abs(below_99 - 0.99) < 0.01, (group, below_99)
    # The low-volume SKUs' upper quantile stays on their own scale (true q0.99 = 3 + 13.3 - 1 ≈ 15.3 units).
    low_q99 = out.loc[out["sku"].str.startswith("low"), level_col(0.99)]
    assert low_q99.max() < 25.0


def _weekly(series: dict[str, list[float]], start: str = "2010-01-04") -> pd.DataFrame:
    rows = [
        (sku, pd.Timestamp(start) + pd.Timedelta(weeks=t), float(y), 1.0, False)
        for sku, values in series.items()
        for t, y in enumerate(values)
    ]
    return pd.DataFrame(rows, columns=["sku", "week", "y", "price", "closed"])


def test_normalising_scale_winsorises_steps_at_a_multiple_of_the_median_non_zero_step() -> None:
    # Steps |diff y|: 2, 2, 4, 4, 0, 100, 100 (sum 212). Non-zero median 4, so the cap is 12 and the scale is
    # mean(2, 2, 4, 4, 0, 12, 12) = 36/7.
    demand = _weekly({"A": [10, 12, 10, 14, 10, 10, 110, 10]})
    scale = normalising_scale(demand, pd.Timestamp("2011-01-03"))
    assert WINSOR_MULTIPLE == 3.0
    assert scale.name == CAL_SCALE_COLUMN
    assert scale["A"] == pytest.approx(36 / 7)
    assert metric_scale(demand, pd.Timestamp("2011-01-03"))["A"] == pytest.approx(212 / 7)  # unwinsorised


def test_normalising_scale_has_every_sku_and_nan_where_undefined_and_ignores_later_weeks() -> None:
    demand = _weekly({"one_week": [5], "constant": [3, 3, 3, 3], "later": [0, 1, 0, 1, 500]})
    cutoff = pd.Timestamp("2010-01-25")  # the fifth week (index 4) of "later" is after the cutoff
    scale = normalising_scale(demand, cutoff)
    assert list(scale.index) == ["constant", "later", "one_week"]
    assert np.isnan(scale["one_week"])
    assert np.isnan(scale["constant"])
    assert scale["later"] == pytest.approx(1.0)
    assert list(calibration_scale(scale.to_numpy())) == [1.0, 1.0, 1.0]


def test_one_historical_spike_does_not_multiply_a_skus_calibrated_offsets() -> None:
    """Calibrated offsets are c * s, so the spiked SKU's upper quantiles scale with s_spiked / s_clean."""
    rng = np.random.default_rng(3)
    hits = rng.random(104) < 0.3
    clean = np.where(hits, rng.integers(5, 40, 104), 0).astype(float)
    spiked = clean.copy()
    spiked[20] = 2_000.0  # one wholesale-sized week, about 100x the typical order
    demand = _weekly({"clean": list(clean), "spiked": list(spiked)})
    cutoff = demand["week"].max()
    robust = normalising_scale(demand, cutoff)
    naive = metric_scale(demand, cutoff)
    assert naive["spiked"] / naive["clean"] > 3.0  # what the old scale did to this SKU's offsets
    assert robust["spiked"] / robust["clean"] < 1.25


def test_calibrators_of_the_unreleased_format_2_are_refused() -> None:
    stored = Calibrator("global", levels=(0.1, 0.9)).fit(
        _frame(np.zeros(9), np.arange(9.0), levels=(0.1, 0.9))
    ).to_dict() | {"format": 2}
    with pytest.raises(ValueError, match="unsupported calibrator format 2"):
        Calibrator.from_dict(stored)


def test_calibration_scale_treats_missing_or_zero_scale_as_one_unit() -> None:
    assert list(calibration_scale([2.5, np.nan, 0.0, -1.0, np.inf])) == [2.5, 1.0, 1.0, 1.0, 1.0]


def test_legacy_format_1_offsets_stay_in_demand_units() -> None:
    """Calibrators stored before normalisation (format 1) keep their meaning: no scale needed or applied."""
    calibration = _frame(np.zeros(99), np.arange(-49.0, 50.0), levels=(0.1, 0.9), scale=10.0)
    current = Calibrator("global", levels=(0.1, 0.9)).fit(calibration).to_dict()
    assert current["format"] == 3
    assert current["normalise"] is True
    assert current["global"]["offsets"] == [-4.0, 4.0]  # residuals divided by the scale 10
    legacy = {key: value for key, value in current.items() if key != "normalise"}
    legacy |= {"format": 1, "global": {"n": 99, "offsets": [-40.0, 40.0]}}
    restored = Calibrator.from_dict(legacy)
    assert restored.normalise is False
    test = _frame(np.array([100.0]), levels=(0.1, 0.9), scale=10.0)
    out = restored.apply(test, {})
    assert list(quantile_matrix(out, (0.1, 0.9))[0]) == [60.0, 140.0]
    normalised = Calibrator.from_dict(current).apply(test, {}, _scales(test))
    assert list(quantile_matrix(normalised, (0.1, 0.9))[0]) == [60.0, 140.0]  # -4 * 10, 4 * 10


# ------------------------------------------------------------------------------------------ fallbacks


def test_mondrian_falls_back_from_tiny_bins_to_horizon_then_global() -> None:
    levels = (0.5,)
    pieces = [
        _frame(np.zeros(60), np.full(60, 1.0), cls="smooth", h=1, levels=levels),  # (smooth, 1): big bin
        _frame(np.zeros(10), np.full(10, 5.0), cls="lumpy", h=1, levels=levels),  # (lumpy, 1): tiny bin
        _frame(np.zeros(5), np.full(5, 9.0), cls="lumpy", h=2, levels=levels),  # h=2 bin: tiny everywhere
    ]
    calibrator = Calibrator("mondrian", levels=levels, min_bin_size=50).fit(
        pd.concat(pieces, ignore_index=True)
    )
    assert set(calibrator.class_horizon_bins) == {("smooth", 1)}
    assert set(calibrator.horizon_bins) == {1}
    assert calibrator.offsets_for("smooth", 1).offsets == (1.0,)
    # (lumpy, 1) has 10 residuals: horizon-1 bin (70 residuals: 60 ones then 10 fives, median rank 36 = 1.0).
    assert calibrator.offsets_for("lumpy", 1).n == 70
    # Horizon 2 has 5 residuals: global bin (75 residuals, rank 38 = 1.0).
    assert calibrator.offsets_for("lumpy", 2).n == 75
    assert calibrator.offsets_for("intermittent", 7).n == 75

    test = pd.concat(
        [
            _frame(np.zeros(1), cls="smooth", h=1, levels=levels),
            _frame(np.zeros(1), cls="lumpy", h=2, levels=levels),
        ],
        ignore_index=True,
    )
    test["sku"] = ["a", "b"]
    out = calibrator.apply(test, {"a": "smooth", "b": "lumpy"}, {"a": 1.0, "b": 1.0})
    assert list(out[level_col(0.5)]) == [1.0, 1.0]


def test_global_bin_is_used_whatever_its_size() -> None:
    calibrator = Calibrator("mondrian", levels=(0.1, 0.9), min_bin_size=50).fit(
        _frame(np.zeros(3), np.array([1.0, 2.0, 3.0]), levels=(0.1, 0.9))
    )
    assert calibrator.horizon_bins == {}
    assert calibrator.class_horizon_bins == {}
    assert calibrator.offsets_for("smooth", 1).offsets == (1.0, 3.0)  # ranks clamp to the sample extremes


# ------------------------------------------------------------------------------------------- tracking


def test_tracking_update_matches_hand_computation() -> None:
    weeks = pd.to_datetime(["2011-01-10", "2011-01-10", "2011-01-17", "2011-01-17"])
    frame = _frame(np.zeros(4), np.array([-1.0, 1.0, 3.0, 3.0]), week=np.asarray(weeks), levels=(0.5,))
    calibrator = Calibrator("tracking", levels=(0.5,), min_bin_size=1, tracking_step=0.05).fit(frame)
    # Conformal start: rank ceil(5 * 0.5) = 3 of (-1, 1, 3, 3) = 3. Step = 0.05 * mean|r| = 0.1.
    # Week 1: both residuals <= 3, c = 3 + 0.1 (0.5 - 1) = 2.95. Week 2: none <= 2.95, c = 2.95 + 0.05 = 3.0.
    assert calibrator.global_bin is not None
    assert calibrator.global_bin.offsets[0] == pytest.approx(3.0)
    first_week_only = Calibrator("tracking", levels=(0.5,), min_bin_size=1).fit(frame.iloc[:2])
    # Start at rank ceil(1.5) = 2 of (-1, 1) = 1; week 1: both <= 1, c = 1 - 0.05 * 1 * 0.5 = 0.975.
    assert first_week_only.global_bin is not None
    assert first_week_only.global_bin.offsets[0] == pytest.approx(0.975)


def test_tracking_follows_an_upward_drift_more_than_mondrian() -> None:
    rng = np.random.default_rng(9)
    weeks = np.repeat(pd.date_range("2011-01-03", periods=10, freq="7D").to_numpy(), 100)
    drift = np.repeat(np.linspace(0.0, 6.0, 10), 100)
    frame = _frame(np.zeros(weeks.size), drift + rng.normal(0, 1, weeks.size), week=weeks)
    tracked = Calibrator("tracking").fit(frame).offsets_for("smooth", 1).offsets
    static = Calibrator("mondrian").fit(frame).offsets_for("smooth", 1).offsets
    median = LEVELS.index(0.5)
    assert tracked[median] > static[median]


# --------------------------------------------------------------------------------------------- apply


def test_apply_sorts_clips_and_keeps_other_columns() -> None:
    rng = np.random.default_rng(1)
    calibration = _frame(rng.uniform(0, 3, 500), rng.uniform(0, 3, 500), spread=2.0)
    test = _frame(np.array([0.2, 5.0]), spread=2.0)
    test["extra"] = ["x", "y"]
    before = test.copy()
    out = Calibrator("mondrian").fit(calibration).apply(test, _classes(test), _scales(test))
    Q = quantile_matrix(out)
    assert (Q >= 0).all()
    assert (np.diff(Q, axis=1) >= 0).all()
    pd.testing.assert_frame_equal(test, before)
    pd.testing.assert_frame_equal(out.drop(columns=level_cols(LEVELS)), test.drop(columns=level_cols(LEVELS)))


def test_none_variant_is_the_identity() -> None:
    test = _frame(np.array([1.0, 2.0]), spread=1.0)
    out = Calibrator("none").fit(test.iloc[0:0]).apply(test, {})
    pd.testing.assert_frame_equal(out, test)


def test_apply_and_fit_fail_loudly_on_bad_inputs() -> None:
    test = _frame(np.array([1.0]))
    with pytest.raises(RuntimeError, match="not fitted"):
        Calibrator("global").apply(test, {})
    with pytest.raises(ValueError, match="without residuals"):
        Calibrator("global").fit(_frame(np.zeros(0), np.zeros(0)))
    with pytest.raises(ValueError, match="lacks columns"):
        Calibrator("mondrian").fit(_frame(np.zeros(3), np.zeros(3)).drop(columns="cls"))
    with pytest.raises(ValueError, match="finite"):
        Calibrator("global").fit(_frame(np.zeros(2), np.array([1.0, np.nan])))
    fitted = Calibrator("mondrian").fit(_frame(np.zeros(3), np.ones(3)))
    with pytest.raises(ValueError, match="no demand class"):
        fitted.apply(test, {}, _scales(test))
    with pytest.raises(ValueError, match="needs the SKUs' scales"):
        fitted.apply(test, _classes(test))
    with pytest.raises(ValueError, match="no normalising scale"):
        fitted.apply(test, _classes(test), {})
    with pytest.raises(ValueError, match="lacks columns"):
        Calibrator("global").fit(_frame(np.zeros(3), np.zeros(3)).drop(columns=CAL_SCALE_COLUMN))
    with pytest.raises(ValueError, match="unknown calibration variant"):
        Calibrator("conformal")  # type: ignore[arg-type]


# ----------------------------------------------------------------------------------------- persistence


@pytest.mark.parametrize("variant", ["none", "global", "mondrian", "tracking"])
def test_json_round_trip_preserves_calibrated_forecasts(variant: str) -> None:
    rng = np.random.default_rng(4)
    n = 600
    cls = rng.choice(["smooth", "lumpy"], n)
    weeks = pd.Timestamp("2011-01-03") + pd.to_timedelta(rng.integers(0, 6, n), unit="W")
    calibration = _frame(
        rng.uniform(1, 9, n), rng.uniform(0, 12, n), cls=cls, h=rng.integers(1, 4, n), week=weeks
    )
    calibrator = Calibrator(variant, min_bin_size=60).fit(calibration)  # type: ignore[arg-type]
    restored = Calibrator.from_dict(json.loads(json.dumps(calibrator.to_dict(), allow_nan=False)))
    assert restored.to_dict() == calibrator.to_dict()
    test = _frame(rng.uniform(1, 9, 50), cls=rng.choice(["smooth", "lumpy"], 50), h=rng.integers(1, 5, 50))
    test["sku"] = [f"T{i}" for i in range(50)]
    pd.testing.assert_frame_equal(
        restored.apply(test, _classes(test), _scales(test)),
        calibrator.apply(test, _classes(test), _scales(test)),
    )


def test_from_dict_rejects_malformed_documents() -> None:
    good = Calibrator("mondrian", min_bin_size=1).fit(_frame(np.zeros(3), np.ones(3))).to_dict()
    with pytest.raises(ValueError, match="format"):
        Calibrator.from_dict({**good, "format": 4})
    with pytest.raises(ValueError, match="normalise"):
        Calibrator.from_dict({**good, "normalise": "yes"})
    with pytest.raises(ValueError, match="malformed"):
        Calibrator.from_dict({**good, "global": {"n": 3, "offsets": [0.0]}})
    bad_class = {**good, "class_horizon": [{**good["class_horizon"][0], "cls": "weird"}]}
    with pytest.raises(ValueError, match="unknown demand class"):
        Calibrator.from_dict(bad_class)
    with pytest.raises(ValueError, match="global offsets"):
        Calibrator.from_dict({**good, "global": None})
