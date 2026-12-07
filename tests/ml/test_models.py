"""Forecasters: hand-checked baselines, statsforecast wiring, LightGBM persistence, Chronos adapters."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import pytest
from scipy import stats as sps

from stockwright.ml.constants import FORECAST_KEY_COLUMNS, LEVELS, level_cols, quantile_matrix
from stockwright.ml.models import (
    MODEL_REGISTRY,
    Chronos2Forecaster,
    ChronosBoltSmallForecaster,
    ETSForecaster,
    Forecaster,
    LightGBMForecaster,
    ModelUnavailable,
    MovingAverageForecaster,
    NaiveForecaster,
    SeasonalNaiveForecaster,
    TSBForecaster,
    build,
    load_model,
)
from stockwright.ml.models.chronos import interpolate_quantiles


def _lightgbm_loadable() -> bool:
    try:
        import lightgbm  # noqa: F401, PLC0415 - probing the optional OpenMP runtime
    except (ImportError, OSError):
        return False
    return True


needs_lightgbm = pytest.mark.skipif(
    not _lightgbm_loadable(), reason="lightgbm or its OpenMP runtime (libomp) cannot be loaded"
)

START = pd.Timestamp("2010-01-04")
LOCAL_MODELS = ("naive", "seasonal_naive", "moving_average", "croston_sba", "tsb", "ets")
SMALL_GBM: dict[str, Any] = {"n_estimators": 15, "levels": (0.1, 0.5, 0.9), "min_data_in_leaf": 20}


def _frame(series: dict[str, list[float]], start: pd.Timestamp = START) -> pd.DataFrame:
    pieces = []
    for sku, values in series.items():
        y = np.asarray(values, dtype=float)
        pieces.append(
            pd.DataFrame(
                {
                    "sku": sku,
                    "week": pd.date_range(start, periods=y.size, freq="7D"),
                    "y": y,
                    "price": np.where(y > 0, 1.5, np.nan),
                    "closed": False,
                }
            )
        )
    return pd.concat(pieces, ignore_index=True)


def _end(series: dict[str, list[float]]) -> pd.Timestamp:
    return START + pd.Timedelta(weeks=max(len(v) for v in series.values()) - 1)


def _point(forecast: pd.DataFrame, sku: str) -> list[float]:
    rows = forecast.loc[forecast["sku"] == sku].sort_values("h")
    return [float(v) for v in rows["q0.5"]]


def _fit_predict(
    model: Forecaster, demand: pd.DataFrame, origin: pd.Timestamp, horizon: int = 3
) -> pd.DataFrame:
    return model.fit(demand, origin).predict(demand, origin, horizon, LEVELS)


# ------------------------------------------------------------------------------------------------ registry


def test_registry_holds_exactly_the_preregistered_ids() -> None:
    assert set(MODEL_REGISTRY) == {
        "naive",
        "seasonal_naive",
        "moving_average",
        "croston_sba",
        "tsb",
        "ets",
        "lightgbm",
        "chronos2",
        "chronos_bolt_small",
    }
    assert all(cls.name == name for name, cls in MODEL_REGISTRY.items())
    point_models = {name for name, cls in MODEL_REGISTRY.items() if not cls.native_quantiles}
    assert point_models == set(LOCAL_MODELS)
    assert {name for name, cls in MODEL_REGISTRY.items() if cls.is_global} == {"lightgbm"}


def test_build_passes_parameters_and_rejects_unknown_ids() -> None:
    model = build("moving_average", window=4)
    assert isinstance(model, MovingAverageForecaster)
    assert model.window == 4
    with pytest.raises(ValueError, match="unknown model"):
        build("prophet")
    with pytest.raises(TypeError):
        build("naive", window=3)


# ------------------------------------------------------------------------------------------- baselines


def test_naive_repeats_the_origin_week() -> None:
    series = {"A": [3.0, 5.0, 2.0], "B": [1.0, 0.0, 0.0, 7.0]}
    demand = _frame(series)
    origin = START + pd.Timedelta(weeks=2)
    forecast = _fit_predict(NaiveForecaster(), demand, origin)
    assert _point(forecast, "A") == [2.0, 2.0, 2.0]
    assert _point(forecast, "B") == [0.0, 0.0, 0.0]  # B's week-3 value (7) is after the origin


def test_seasonal_naive_reads_one_season_back_with_zeros_before_first_sale() -> None:
    demand = _frame({"A": [float(v) for v in range(1, 11)], "B": [4.0, 6.0]}, start=START)
    demand.loc[demand["sku"] == "B", "week"] += pd.Timedelta(weeks=8)
    origin = START + pd.Timedelta(weeks=9)
    forecast = _fit_predict(SeasonalNaiveForecaster(season_length=4), demand, origin, horizon=6)
    # A: series 1..10 with origin at index 9; target 9+h takes index 9 + h - 4 * ceil(h / 4).
    assert _point(forecast, "A") == [7.0, 8.0, 9.0, 10.0, 7.0, 8.0]
    # B: two weeks of history (index 0 = 4, 1 = 6); one season back from h=1,2 is before its first sale.
    assert _point(forecast, "B") == [0.0, 0.0, 4.0, 6.0, 0.0, 0.0]


def test_moving_average_uses_available_weeks_when_history_is_short() -> None:
    demand = _frame({"A": [1.0, 2.0, 3.0, 4.0, 5.0, 6.0], "B": [3.0, 0.0]})
    origin = START + pd.Timedelta(weeks=5)
    demand = demand.loc[~((demand["sku"] == "B") & (demand["week"] > origin))]
    demand.loc[demand["sku"] == "B", "week"] += pd.Timedelta(weeks=4)
    forecast = _fit_predict(MovingAverageForecaster(window=4), demand, origin)
    assert _point(forecast, "A") == [4.5] * 3
    assert _point(forecast, "B") == [1.5] * 3


def test_point_models_fill_every_level_and_follow_the_forecast_schema(demand: pd.DataFrame) -> None:
    origin = pd.Timestamp("2011-04-25")
    forecast = _fit_predict(NaiveForecaster(), demand, origin, horizon=8)
    assert list(forecast.columns) == [*FORECAST_KEY_COLUMNS, *level_cols(LEVELS)]
    Q = quantile_matrix(forecast)
    assert (Q[:, :1] == Q).all()
    assert set(forecast["h"]) == set(range(1, 9))
    assert ((forecast["week"] - forecast["origin"]) == forecast["h"] * pd.Timedelta(weeks=1)).all()
    assert (forecast["model"] == "naive").all()
    assert set(forecast["sku"]) == set(demand.loc[demand["week"] <= origin, "sku"])


# -------------------------------------------------------------------------------------- statsforecast


def test_croston_sba_on_constant_demand_applies_the_bias_correction() -> None:
    demand = _frame({"A": [3.0] * 20})
    forecast = _fit_predict(build("croston_sba"), demand, _end({"A": [3.0] * 20}))
    # Croston's size/interval ratio is exactly 3 on constant demand; SBA multiplies by 1 - alpha/2 = 0.95.
    assert _point(forecast, "A") == pytest.approx([2.85] * 3)


def test_tsb_probability_decays_by_one_minus_alpha_after_the_last_sale() -> None:
    for n in (2, 5, 9):
        values = [1.0] + [0.0] * (n - 1)
        demand = _frame({"A": values})
        forecast = _fit_predict(TSBForecaster(alpha_d=0.1, alpha_p=0.1), demand, _end({"A": values}))
        assert _point(forecast, "A") == pytest.approx([0.9 ** (n - 1)] * 3)


def test_ets_uses_history_mean_for_series_too_short_to_identify() -> None:
    rng = np.random.default_rng(3)
    long = list(rng.poisson(4, 30).astype(float) + 1)
    series = {"long": long, "short": [2.0, 0.0, 4.0]}
    demand = _frame(series)
    demand.loc[demand["sku"] == "short", "week"] += pd.Timedelta(weeks=27)
    forecast = _fit_predict(ETSForecaster(), demand, _end(series))
    assert _point(forecast, "short") == pytest.approx([2.0] * 3)
    assert np.isfinite(_point(forecast, "long")).all()


@pytest.mark.parametrize("name", ["croston_sba", "tsb", "ets"])
def test_statsforecast_batches_match_single_series_fits(demand: pd.DataFrame, name: str) -> None:
    origin = pd.Timestamp("2011-04-25")
    together = _fit_predict(build(name), demand, origin, horizon=4)
    for sku in ("SKU001", "SKU006"):
        alone = _fit_predict(build(name), demand.loc[demand["sku"] == sku], origin, horizon=4)
        np.testing.assert_allclose(_point(together, sku), _point(alone, sku), rtol=1e-9)


# ---------------------------------------------------------------------------------------- leakage guards


def test_predict_requires_fit_and_refuses_origins_before_the_cutoff(demand: pd.DataFrame) -> None:
    origin = pd.Timestamp("2011-04-25")
    with pytest.raises(RuntimeError, match="fit"):
        NaiveForecaster().predict(demand, origin, 2, LEVELS)
    model = NaiveForecaster().fit(demand, origin)
    with pytest.raises(ValueError, match="after the origin"):
        model.predict(demand, origin - pd.Timedelta(weeks=1), 2, LEVELS)


def test_predict_rejects_series_that_stop_before_the_origin() -> None:
    demand = _frame({"A": [1.0] * 10, "B": [1.0] * 6})
    with pytest.raises(ValueError, match="end before the origin"):
        _fit_predict(NaiveForecaster(), demand, START + pd.Timedelta(weeks=9))


@pytest.mark.parametrize("levels", [(), (0.5, 0.1), (0.0, 0.5), (0.5, 1.0)])
def test_predict_rejects_invalid_levels(demand: pd.DataFrame, levels: tuple[float, ...]) -> None:
    origin = pd.Timestamp("2011-04-25")
    model = NaiveForecaster().fit(demand, origin)
    with pytest.raises(ValueError, match="levels"):
        model.predict(demand, origin, 2, levels)


# ------------------------------------------------------------------------------------------- persistence


@pytest.mark.parametrize("name", LOCAL_MODELS)
def test_local_models_round_trip_through_json(demand: pd.DataFrame, tmp_path: Path, name: str) -> None:
    origin = pd.Timestamp("2011-04-25")
    model = build(name).fit(demand, origin)
    model.save(tmp_path)
    assert sorted(p.name for p in tmp_path.iterdir()) == ["model.json"]
    restored = load_model(tmp_path)
    assert type(restored) is type(model)
    assert restored.params() == model.params()
    assert restored.cutoff == origin
    pd.testing.assert_frame_equal(
        restored.predict(demand, origin, 4, LEVELS), model.predict(demand, origin, 4, LEVELS)
    )


def test_load_rejects_a_directory_of_another_model(demand: pd.DataFrame, tmp_path: Path) -> None:
    NaiveForecaster().fit(demand, pd.Timestamp("2011-04-25")).save(tmp_path)
    with pytest.raises(ValueError, match="'naive' model"):
        MovingAverageForecaster.load(tmp_path)
    document = json.loads((tmp_path / "model.json").read_text())
    document["format"] = 99
    (tmp_path / "model.json").write_text(json.dumps(document))
    with pytest.raises(ValueError, match="unsupported model format"):
        load_model(tmp_path)


# ---------------------------------------------------------------------------------------------- LightGBM


@needs_lightgbm
def test_lightgbm_quantiles_are_sorted_non_negative_and_reproducible(demand: pd.DataFrame) -> None:
    cutoff = pd.Timestamp("2011-03-28")
    first = LightGBMForecaster(**SMALL_GBM).fit(demand, cutoff)
    second = LightGBMForecaster(**SMALL_GBM).fit(demand, cutoff)
    origin = pd.Timestamp("2011-04-25")
    forecast = first.predict(demand, origin, 8, (0.1, 0.5, 0.9))
    Q = quantile_matrix(forecast, (0.1, 0.5, 0.9))
    assert (np.diff(Q, axis=1) >= 0).all()
    assert (Q >= 0).all()
    assert Q[:, 2].mean() > Q[:, 0].mean()
    pd.testing.assert_frame_equal(forecast, second.predict(demand, origin, 8, (0.1, 0.5, 0.9)))


@needs_lightgbm
def test_lightgbm_save_load_gives_identical_predictions(demand: pd.DataFrame, tmp_path: Path) -> None:
    cutoff = pd.Timestamp("2011-04-25")
    model = LightGBMForecaster(**SMALL_GBM).fit(demand, cutoff)
    model.save(tmp_path)
    files = sorted(p.name for p in tmp_path.iterdir())
    assert files == ["booster_q0.1.txt", "booster_q0.5.txt", "booster_q0.9.txt", "model.json"]
    assert (tmp_path / "booster_q0.5.txt").read_text().startswith("tree")
    restored = load_model(tmp_path)
    for origin in (cutoff, cutoff + pd.Timedelta(weeks=3)):
        expected = model.predict(demand, origin, 8, (0.1, 0.5, 0.9))
        actual = restored.predict(demand, origin, 8, (0.1, 0.5, 0.9))
        np.testing.assert_array_equal(
            quantile_matrix(actual, (0.1, 0.5, 0.9)), quantile_matrix(expected, (0.1, 0.5, 0.9))
        )


@needs_lightgbm
def test_lightgbm_rejects_untrained_levels_horizons_and_feature_drift(
    demand: pd.DataFrame, tmp_path: Path
) -> None:
    cutoff = pd.Timestamp("2011-04-25")
    model = LightGBMForecaster(**{**SMALL_GBM, "horizon": 4}).fit(demand, cutoff)
    with pytest.raises(ValueError, match="no booster"):
        model.predict(demand, cutoff, 4, (0.25, 0.5))
    with pytest.raises(ValueError, match="horizons up to 4"):
        model.predict(demand, cutoff, 5, (0.5,))
    model.save(tmp_path)
    document = json.loads((tmp_path / "model.json").read_text())
    document["state"]["feature_columns"] = ["h", "lag_1"]
    (tmp_path / "model.json").write_text(json.dumps(document))
    with pytest.raises(ValueError, match="different feature set"):
        load_model(tmp_path)


@needs_lightgbm
def test_lightgbm_needs_observed_targets_before_the_cutoff() -> None:
    demand = _frame({"A": [1.0]})
    with pytest.raises(ValueError, match="no training rows"):
        LightGBMForecaster(**SMALL_GBM).fit(demand, START)


# ----------------------------------------------------------------------------------------------- Chronos


def test_interpolation_is_exact_for_normal_quantile_functions() -> None:
    native = (0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9)
    mu, sigma = np.array([[10.0], [3.0]]), np.array([[2.0], [0.5]])
    values = mu + sigma * sps.norm.ppf(native)
    mapped = interpolate_quantiles(native, values, LEVELS)
    np.testing.assert_allclose(mapped, mu + sigma * sps.norm.ppf(LEVELS), rtol=1e-12)


def test_interpolation_is_monotone_and_reproduces_native_nodes() -> None:
    rng = np.random.default_rng(11)
    native = (0.01, 0.05, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 0.95, 0.99)
    values = np.sort(rng.gamma(2.0, 3.0, size=(50, 8, len(native))), axis=-1)
    values[0, 0, :] = values[0, 0, ::-1]  # unsorted input is sorted first
    mapped = interpolate_quantiles(native, values, LEVELS)
    assert mapped.shape == (50, 8, len(LEVELS))
    assert (np.diff(mapped, axis=-1) >= -1e-12).all()
    shared = [LEVELS.index(q) for q in native]
    np.testing.assert_allclose(mapped[..., shared], np.sort(values, axis=-1), rtol=1e-12)


def test_interpolation_validates_its_inputs() -> None:
    with pytest.raises(ValueError, match="native levels"):
        interpolate_quantiles((0.5,), np.zeros((2, 1)), LEVELS)
    with pytest.raises(ValueError, match="last axis"):
        interpolate_quantiles((0.1, 0.9), np.zeros((2, 3)), LEVELS)


@pytest.mark.parametrize("cls", [Chronos2Forecaster, ChronosBoltSmallForecaster])
def test_chronos_reports_missing_weights_as_unavailable(
    demand: pd.DataFrame, tmp_path: Path, cls: type
) -> None:
    origin = pd.Timestamp("2011-04-25")
    with pytest.raises(ModelUnavailable, match="does not exist"):
        cls(model_path=str(tmp_path / "absent")).fit(demand, origin)
    empty = tmp_path / "empty"
    empty.mkdir()
    with pytest.raises(ModelUnavailable, match=r"no config\.json"):
        cls(model_path=str(empty)).fit(demand, origin)


def test_chronos_reports_uncached_hub_models_as_unavailable(demand: pd.DataFrame, tmp_path: Path) -> None:
    pytest.importorskip("huggingface_hub")
    model = Chronos2Forecaster(model_path="amazon/chronos-2", cache_dir=str(tmp_path))
    with pytest.raises(ModelUnavailable, match="no cached weights"):
        model.fit(demand, pd.Timestamp("2011-04-25"))


@pytest.mark.tsfm
@pytest.mark.parametrize(
    ("cls", "model_path"),
    [
        (Chronos2Forecaster, "autogluon/chronos-2-small"),
        (ChronosBoltSmallForecaster, "amazon/chronos-bolt-tiny"),
    ],
)
def test_chronos_smoke_on_three_short_series(tmp_path: Path, cls: type, model_path: str) -> None:
    pytest.importorskip("torch")
    pytest.importorskip("chronos")
    series = {
        "flat": [5.0] * 30,
        "trend": [float(v) for v in range(1, 25)],
        "sparse": [2.0, 0.0, 0.0, 3.0] * 5,
    }
    demand = _frame(series)
    demand.loc[demand["sku"] == "trend", "week"] += pd.Timedelta(weeks=6)
    demand.loc[demand["sku"] == "sparse", "week"] += pd.Timedelta(weeks=10)
    origin = _end(series)
    model = cls(model_path=model_path, batch_size=2)
    try:
        model.fit(demand, origin)
    except ModelUnavailable as exc:
        pytest.skip(f"weights not cached here: {exc}")
    forecast = model.predict(demand, origin, 8, LEVELS)

    assert len(forecast) == 3 * 8
    Q = quantile_matrix(forecast)
    assert (np.diff(Q, axis=1) >= 0).all()
    assert (Q >= 0).all()
    assert _point(forecast, "flat") == pytest.approx([5.0] * 8, abs=0.5)
    assert np.mean(_point(forecast, "trend")) > 20.0

    perturbed = demand.copy()
    perturbed = pd.concat([perturbed, _frame({"later": [9.0] * 3}, start=origin + pd.Timedelta(weeks=1))])
    pd.testing.assert_frame_equal(model.predict(perturbed, origin, 8, LEVELS), forecast)

    model.save(tmp_path)
    restored = load_model(tmp_path)
    assert restored.params()["weights_revision"] == model.weights_revision
    pd.testing.assert_frame_equal(restored.predict(demand, origin, 8, LEVELS), forecast)
