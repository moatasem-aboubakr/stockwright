"""Backtest harness: truncation, refit cadence, calibration windows, unavailable models, end-to-end run."""

from __future__ import annotations

from collections.abc import Callable
from typing import Any, ClassVar, Self

import numpy as np
import pandas as pd
import pytest

from stockwright.ml.backtest import BacktestConfig, ModelSpec, calibration_window, run_backtest
from stockwright.ml.constants import FORECAST_KEY_COLUMNS, LEVELS, level_cols, quantile_matrix
from stockwright.ml.data.classify import classify
from stockwright.ml.metrics import metric_scale, summarise
from stockwright.ml.models import MODEL_REGISTRY, Forecaster, ModelUnavailable, NaiveForecaster
from stockwright.ml.models.base import JSONValue


def _lightgbm_loadable() -> bool:
    try:
        import lightgbm  # noqa: F401, PLC0415 - probing the optional OpenMP runtime
    except (ImportError, OSError):
        return False
    return True


needs_lightgbm = pytest.mark.skipif(
    not _lightgbm_loadable(), reason="lightgbm or its OpenMP runtime (libomp) cannot be loaded"
)

FIRST_ORIGIN = pd.Timestamp("2011-04-25")


def _origins(n: int) -> tuple[pd.Timestamp, ...]:
    return tuple(pd.date_range(FIRST_ORIGIN, periods=n, freq="7D"))


class SpyForecaster(Forecaster):
    """Records what the harness passes; overrides the public methods so the base-class guards do not apply."""

    name: ClassVar[str] = "spy"
    native_quantiles: ClassVar[bool] = False
    calls: ClassVar[list[tuple[str, pd.Timestamp, pd.Timestamp]]] = []
    seeds: ClassVar[list[int]] = []

    def params(self) -> dict[str, JSONValue]:
        return {}

    def fit(self, demand: pd.DataFrame, cutoff: pd.Timestamp) -> Self:
        self.calls.append(("fit", pd.Timestamp(cutoff), demand["week"].max()))
        self.cutoff = pd.Timestamp(cutoff)
        return self

    def predict(self, demand: pd.DataFrame, origin: pd.Timestamp, horizon: int, levels: Any) -> pd.DataFrame:
        self.calls.append(("predict", pd.Timestamp(origin), demand["week"].max()))
        return NaiveForecaster().fit(demand, origin).predict(demand, origin, horizon, levels)

    def _predict(self, history: pd.DataFrame, origin: pd.Timestamp, horizon: int, levels: Any) -> Any:
        raise AssertionError("not used")


class GlobalSpy(SpyForecaster):
    name: ClassVar[str] = "global_spy"
    is_global: ClassVar[bool] = True
    stochastic: ClassVar[bool] = True

    def __init__(self, seed: int) -> None:
        super().__init__()
        self.seeds.append(seed)


class BrokenAtThirdOrigin(SpyForecaster):
    name: ClassVar[str] = "broken"

    def predict(self, demand: pd.DataFrame, origin: pd.Timestamp, horizon: int, levels: Any) -> pd.DataFrame:
        if origin >= FIRST_ORIGIN + pd.Timedelta(weeks=2):
            raise ModelUnavailable("weights vanished")
        return super().predict(demand, origin, horizon, levels)


REGISTRY: dict[str, type[Forecaster]] = {
    **MODEL_REGISTRY,
    "spy": SpyForecaster,
    "global_spy": GlobalSpy,
    "broken": BrokenAtThirdOrigin,
}


@pytest.fixture(autouse=True)
def _reset_spy() -> None:
    SpyForecaster.calls.clear()
    SpyForecaster.seeds.clear()


def test_harness_truncates_before_every_fit_and_predict(demand: pd.DataFrame) -> None:
    origins = _origins(5)
    config = BacktestConfig(models=(ModelSpec("spy"),), origins=origins, calibration_variants=("none",))
    run_backtest(demand, config, registry=REGISTRY)
    fits = [(c, seen) for kind, c, seen in SpyForecaster.calls if kind == "fit"]
    predicts = [(o, seen) for kind, o, seen in SpyForecaster.calls if kind == "predict"]
    assert [c for c, _ in fits] == list(origins)  # local models: refit at every origin
    assert [o for o, _ in predicts] == list(origins)
    assert all(seen == cutoff for cutoff, seen in fits + predicts)  # nothing after the origin was passed


def test_global_models_refit_on_the_cadence_with_the_config_seed(demand: pd.DataFrame) -> None:
    config = BacktestConfig(
        models=(ModelSpec("global_spy"),),
        origins=_origins(6),
        refit_every=4,
        calibration_variants=(),
        seed=123,
    )
    run_backtest(demand, config, registry=REGISTRY)
    fits = [c for kind, c, _ in SpyForecaster.calls if kind == "fit"]
    assert fits == [FIRST_ORIGIN, FIRST_ORIGIN + pd.Timedelta(weeks=4)]
    assert SpyForecaster.seeds == [123]


def test_unavailable_models_are_reported_not_dropped_silently(demand: pd.DataFrame) -> None:
    config = BacktestConfig(
        models=(
            ModelSpec("broken"),
            ModelSpec("naive"),
            ModelSpec("chronos2", {"model_path": "/no/weights"}),
        ),
        origins=_origins(4),
        calibration_variants=("none", "global"),
    )
    result = run_backtest(demand, config, registry=REGISTRY)
    assert set(result.unavailable) == {"broken", "chronos2"}
    assert "weights vanished" in result.unavailable["broken"]
    assert "does not exist" in result.unavailable["chronos2"]
    assert set(result.raw["model"]) == {"naive"}
    assert set(result.timing) == {"naive"}
    assert all(set(frame["model"]) == {"naive"} for frame in result.calibrated.values())


def test_calibration_window_selects_only_observed_recent_residuals() -> None:
    origins = tuple(pd.date_range("2011-01-03", periods=10, freq="7D"))
    rows = [{"origin": o, "h": h, "week": o + pd.Timedelta(weeks=h)} for o in origins for h in range(1, 4)]
    scored = pd.DataFrame(rows)
    current = origins[9]
    window = calibration_window(scored, current, origins, window=3)
    assert set(window["origin"]) == set(origins[6:9])  # the last 3 origins before the current one
    assert (window["week"] <= current).all()
    # Origin 8 contributes only h=1, origin 7 h<=2, origin 6 all three horizons.
    assert sorted(zip(window["origin"], window["h"], strict=True)) == sorted(
        [(origins[6], 1), (origins[6], 2), (origins[6], 3), (origins[7], 1), (origins[7], 2), (origins[8], 1)]
    )
    assert calibration_window(scored, origins[0], origins, window=8).empty


def test_post_origin_data_cannot_change_any_forecast_up_to_that_origin(demand: pd.DataFrame) -> None:
    """End-to-end leakage check over raw and calibrated forecasts, including the calibration windows."""
    origins = _origins(6)
    config = BacktestConfig(
        models=(ModelSpec("naive"), ModelSpec("moving_average")),
        origins=origins,
        calibration_window=3,
        min_bin_size=20,
    )
    boundary = origins[3]
    perturbed = demand.copy()
    after = perturbed["week"] > boundary
    perturbed.loc[after, "y"] = np.random.default_rng(0).poisson(50, int(after.sum())).astype(float)
    base, other = run_backtest(demand, config), run_backtest(perturbed, config)
    columns = [*FORECAST_KEY_COLUMNS, *level_cols(LEVELS)]
    pairs = [(base.raw, other.raw), *((base.calibrated[v], other.calibrated[v]) for v in base.calibrated)]
    for left, right in pairs:
        keep_left, keep_right = left["origin"] <= boundary, right["origin"] <= boundary
        assert keep_left.any()
        pd.testing.assert_frame_equal(
            left.loc[keep_left, columns].reset_index(drop=True),
            right.loc[keep_right, columns].reset_index(drop=True),
        )
    later = base.raw["origin"] > boundary
    assert not np.array_equal(
        quantile_matrix(base.raw.loc[later]), quantile_matrix(other.raw.loc[other.raw["origin"] > boundary])
    )


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        ({"models": ()}, "at least one model"),
        ({"models": (ModelSpec("naive"), ModelSpec("naive"))}, "unique"),
        ({"models": (ModelSpec("naive", label="a"), ModelSpec("naive", label="a"))}, "unique"),
        ({"origins": (FIRST_ORIGIN + pd.Timedelta(weeks=1), FIRST_ORIGIN)}, "increasing"),
        ({"origins": (FIRST_ORIGIN + pd.Timedelta(days=2),)}, "Mondays"),
        ({"refit_every": 0}, "positive"),
        ({"calibration_variants": ("isotonic",)}, "unknown calibration"),
    ],
)
def test_config_validation(kwargs: dict[str, Any], message: str) -> None:
    base: dict[str, Any] = {"models": (ModelSpec("naive"),), "origins": _origins(2)}
    with pytest.raises(ValueError, match=message):
        BacktestConfig(**{**base, **kwargs})


@pytest.mark.parametrize(
    ("make_config", "message"),
    [
        (lambda: BacktestConfig(models=(ModelSpec("arima"),), origins=_origins(1)), "unknown models"),
        (
            lambda: BacktestConfig(models=(ModelSpec("naive"),), origins=(pd.Timestamp("2012-01-02"),)),
            "within the demand panel",
        ),
    ],
)
def test_run_rejects_unknown_models_and_origins_outside_the_panel(
    demand: pd.DataFrame, make_config: Callable[[], BacktestConfig], message: str
) -> None:
    with pytest.raises(ValueError, match=message):
        run_backtest(demand, make_config())


@needs_lightgbm
def test_end_to_end_backtest_on_a_small_panel(
    demand_factory: Callable[..., tuple[pd.DataFrame, pd.DataFrame]],
) -> None:
    demand, _ = demand_factory(n_skus=30, n_weeks=110, seed=99)
    origins = _origins(6)
    config = BacktestConfig(
        models=(
            ModelSpec("seasonal_naive"),
            ModelSpec("croston_sba"),
            ModelSpec("ets"),
            ModelSpec("lightgbm", {"n_estimators": 20, "min_data_in_leaf": 20}, label="lgbm_small"),
        ),
        origins=origins,
        calibration_window=4,
        min_bin_size=30,
    )
    result = run_backtest(demand, config)

    models = {"seasonal_naive", "croston_sba", "ets", "lgbm_small"}
    assert result.unavailable == {}
    assert set(result.raw["model"]) == models
    assert list(result.raw.columns) == [
        *FORECAST_KEY_COLUMNS,
        *level_cols(LEVELS),
        "y",
        "cls",
        "scale",
        "cal_scale",
    ]
    skus_at = {o: demand.loc[demand["week"] == o, "sku"].nunique() for o in origins}
    assert len(result.raw) == len(models) * config.horizon * sum(skus_at.values())
    Q = quantile_matrix(result.raw)
    assert (np.diff(Q, axis=1) >= 0).all()
    assert (Q >= 0).all()

    # Scored context: the actual of the target week, class and scale at the origin.
    actual = demand.set_index(["sku", "week"])["y"]
    np.testing.assert_array_equal(
        result.raw["y"], actual.reindex(pd.MultiIndex.from_frame(result.raw[["sku", "week"]])).to_numpy()
    )
    last = result.raw.loc[result.raw["origin"] == origins[-1]].drop_duplicates("sku").set_index("sku")
    pd.testing.assert_series_equal(
        last["cls"], classify(demand, origins[-1]).reindex(last.index), check_names=False
    )
    pd.testing.assert_series_equal(
        last["scale"], metric_scale(demand, origins[-1]).reindex(last.index), check_names=False
    )

    assert result.timing["lgbm_small"].n_fits == 2
    assert result.timing["ets"].n_fits == 6
    assert all(t.n_predicts == 6 and t.predict_seconds > 0 for t in result.timing.values())
    none = result.calibrated["none"]
    assert set(none["origin"]) == set(origins)
    for variant in ("global", "mondrian", "tracking"):
        frame = result.calibrated[variant]
        assert set(frame["origin"]) == set(origins[1:])  # the first origin has no observed residual
        assert (frame["variant"] == variant).all()
        Q = quantile_matrix(frame)
        assert (np.diff(Q, axis=1) >= 0).all()
        assert (Q >= 0).all()

    table = summarise(pd.concat(result.calibrated.values(), ignore_index=True))
    sql = table.loc[(table["by"] == "overall") & (table["metric"] == "sql"), "value"]
    assert len(sql) == len(models) * 4
    assert np.isfinite(sql).all()
