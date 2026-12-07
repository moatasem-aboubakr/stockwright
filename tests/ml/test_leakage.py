"""Property tests: nothing after the origin (or cutoff) can change features, fits or forecasts.

Each example perturbs every row after the origin: demand and price are redrawn (including extreme values),
closure flags are flipped at random, the panel may be cut short after the origin and an unseen SKU may start
after it. Features and every forecaster's output must be bit-for-bit identical.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd
import pytest
from hypothesis import HealthCheck, given, settings
from hypothesis import strategies as st

from stockwright.ml.constants import LEVELS
from stockwright.ml.features import prediction_rows, training_rows
from stockwright.ml.models import LightGBMForecaster, build


def _lightgbm_loadable() -> bool:
    try:
        import lightgbm  # noqa: F401, PLC0415 - probing the optional OpenMP runtime
    except (ImportError, OSError):
        return False
    return True


needs_lightgbm = pytest.mark.skipif(
    not _lightgbm_loadable(), reason="lightgbm or its OpenMP runtime (libomp) cannot be loaded"
)

WEEKS = pd.date_range("2009-12-07", periods=104, freq="7D")
# Origins late enough for 52-week features and early enough to leave post-origin rows to perturb.
ORIGINS = st.sampled_from(list(WEEKS[56:100]))


@dataclass(frozen=True)
class Perturbation:
    seed: int
    cut: bool  # end the panel 1-3 weeks after the origin
    new_sku: bool  # add a SKU whose first sale is after the origin
    scale: float  # multiplier of the redrawn demand (1e6 exercises extreme values)


PERTURBATION = st.builds(
    Perturbation,
    seed=st.integers(0, 2**32 - 1),
    cut=st.booleans(),
    new_sku=st.booleans(),
    scale=st.sampled_from([1.0, 1e6]),
)
# The Demand fixture is only read (perturb_after copies it), so reusing it across examples is safe.
FIXTURE_SETTINGS = settings(deadline=None, suppress_health_check=[HealthCheck.function_scoped_fixture])


def perturb_after(demand: pd.DataFrame, origin: pd.Timestamp, spec: Perturbation) -> pd.DataFrame:
    rng = np.random.default_rng(spec.seed)
    out = demand.copy()
    after = out["week"] > origin
    n = int(after.sum())
    out.loc[after, "y"] = rng.poisson(5, n) * spec.scale
    out.loc[after, "price"] = np.where(rng.random(n) < 0.3, np.nan, rng.uniform(0.01, 1e4, n))
    out.loc[after, "closed"] = rng.random(n) < 0.5
    if spec.cut:
        last = origin + pd.Timedelta(weeks=int(rng.integers(1, 4)))
        out = out.loc[out["week"] <= last]
    if spec.new_sku:
        weeks = pd.date_range(origin + pd.Timedelta(weeks=1), periods=3, freq="7D")
        newcomer = pd.DataFrame({"sku": "NEW", "week": weeks, "y": 9.0, "price": 1.0, "closed": False})
        out = pd.concat([out, newcomer], ignore_index=True)
    return out.sample(frac=1.0, random_state=int(rng.integers(0, 2**31)))  # row order must not matter either


@settings(FIXTURE_SETTINGS, max_examples=40)
@given(origin=ORIGINS, spec=PERTURBATION)
def test_prediction_rows_ignore_everything_after_the_origin(
    demand: pd.DataFrame, origin: pd.Timestamp, spec: Perturbation
) -> None:
    expected = prediction_rows(demand, origin, 8)
    pd.testing.assert_frame_equal(prediction_rows(perturb_after(demand, origin, spec), origin, 8), expected)


@settings(FIXTURE_SETTINGS, max_examples=12)
@given(cutoff=ORIGINS, spec=PERTURBATION)
def test_training_rows_ignore_everything_after_the_cutoff(
    demand: pd.DataFrame, cutoff: pd.Timestamp, spec: Perturbation
) -> None:
    expected = training_rows(demand, cutoff, 8)
    pd.testing.assert_frame_equal(training_rows(perturb_after(demand, cutoff, spec), cutoff, 8), expected)


@pytest.mark.parametrize("name", ["naive", "seasonal_naive", "moving_average", "croston_sba", "tsb", "ets"])
def test_local_forecasts_ignore_everything_after_the_origin(demand: pd.DataFrame, name: str) -> None:
    @settings(max_examples=10, deadline=None)
    @given(origin=ORIGINS, spec=PERTURBATION)
    def check(origin: pd.Timestamp, spec: Perturbation) -> None:
        perturbed = perturb_after(demand, origin, spec)
        expected = build(name).fit(demand, origin).predict(demand, origin, 8, LEVELS)
        actual = build(name).fit(perturbed, origin).predict(perturbed, origin, 8, LEVELS)
        pd.testing.assert_frame_equal(actual, expected)

    check()


@needs_lightgbm
def test_lightgbm_fit_and_predict_ignore_everything_after_their_cutoffs(demand: pd.DataFrame) -> None:
    params: dict[str, Any] = {"n_estimators": 10, "levels": (0.1, 0.5, 0.9), "min_data_in_leaf": 20}
    cutoff = pd.Timestamp("2011-03-28")
    reference = LightGBMForecaster(**params).fit(demand, cutoff)

    @settings(max_examples=10, deadline=None)
    @given(weeks_ahead=st.integers(0, 20), spec=PERTURBATION)
    def predict_check(weeks_ahead: int, spec: Perturbation) -> None:
        origin = cutoff + pd.Timedelta(weeks=weeks_ahead)
        perturbed = perturb_after(demand, origin, spec)
        pd.testing.assert_frame_equal(
            reference.predict(perturbed, origin, 8, (0.1, 0.5, 0.9)),
            reference.predict(demand, origin, 8, (0.1, 0.5, 0.9)),
        )

    @settings(max_examples=3, deadline=None)
    @given(spec=PERTURBATION)
    def fit_check(spec: Perturbation) -> None:
        refit = LightGBMForecaster(**params).fit(perturb_after(demand, cutoff, spec), cutoff)
        pd.testing.assert_frame_equal(
            refit.predict(demand, cutoff, 8, (0.1, 0.5, 0.9)),
            reference.predict(demand, cutoff, 8, (0.1, 0.5, 0.9)),
        )

    predict_check()
    fit_check()
