"""Sample paths from quantile forecasts: marginals, copula dependence, tails, autocorrelation helper."""

from __future__ import annotations

import numpy as np
import pytest
from scipy import stats

from stockwright.ml.constants import LEVELS, SEED
from stockwright.ml.paths import lag1_autocorrelation, quantile_function, sample_paths

LV = np.asarray(LEVELS)


def normal_quantiles(mean: float, sd: float) -> np.ndarray:
    return mean + sd * np.asarray(stats.norm.ppf(LV), dtype=float)


def test_quantile_function_reproduces_the_forecast_at_every_level() -> None:
    q = normal_quantiles(50.0, 10.0)
    np.testing.assert_allclose(quantile_function(q, LEVELS, LV), q, rtol=0, atol=1e-12)


def test_quantile_function_is_linear_between_levels() -> None:
    q = np.array([2.0, 4.0, 10.0])
    levels = (0.1, 0.5, 0.9)
    np.testing.assert_allclose(quantile_function(q, levels, [0.3, 0.7, 0.8]), [3.0, 7.0, 8.5])


def test_tails_are_exponential_from_the_outermost_spacings() -> None:
    q = np.array([2.0, 4.0, 10.0])
    levels = (0.1, 0.5, 0.9)
    beta_hi = (10.0 - 4.0) / np.log(0.5 / 0.1)
    beta_lo = (4.0 - 2.0) / np.log(0.5 / 0.1)
    expected_hi = 10.0 + beta_hi * np.log(0.1 / 0.01)
    expected_lo = max(0.0, 2.0 - beta_lo * np.log(0.1 / 0.05))
    np.testing.assert_allclose(quantile_function(q, levels, [0.99, 0.05]), [expected_hi, expected_lo])


def test_quantile_function_is_monotone_floored_and_finite_at_the_extremes() -> None:
    q = np.array([0.0, 1.0, 1.0, 5.0])
    levels = (0.05, 0.3, 0.6, 0.95)
    u = np.concatenate(([0.0], np.linspace(1e-9, 1 - 1e-9, 2001), [1.0]))
    x = quantile_function(q, levels, u)
    assert np.all(np.isfinite(x))
    assert np.all(x >= 0.0)
    assert np.all(np.diff(x) >= 0.0)
    assert x[0] == 0.0


def test_quantile_function_broadcasts_over_leading_axes() -> None:
    q = np.stack([normal_quantiles(20.0, 2.0), normal_quantiles(40.0, 4.0)])
    out = quantile_function(q[:, None, :], LEVELS, np.full((2, 3), 0.5))
    np.testing.assert_allclose(out, [[20.0] * 3, [40.0] * 3])


@pytest.mark.parametrize(
    ("q", "levels"),
    [
        (np.array([3.0, 2.0, 4.0]), (0.1, 0.5, 0.9)),
        (np.array([1.0, 2.0, np.nan]), (0.1, 0.5, 0.9)),
        (np.array([1.0, 2.0, 3.0]), (0.1, 0.9, 0.5)),
        (np.array([1.0, 2.0, 3.0]), (0.0, 0.5, 0.9)),
        (np.array([1.0, 2.0]), (0.1, 0.5, 0.9)),
    ],
)
def test_quantile_function_rejects_invalid_inputs(q: np.ndarray, levels: tuple[float, ...]) -> None:
    with pytest.raises(ValueError, match=r"quantile|levels"):
        quantile_function(q, levels, [0.5])


def test_sample_marginals_reproduce_the_input_quantiles() -> None:
    horizon = 4
    Q = np.stack(
        [
            np.stack([normal_quantiles(30.0 + 5 * h, 6.0) for h in range(horizon)]),
            np.stack([normal_quantiles(80.0, 3.0 + h) for h in range(horizon)]),
        ]
    )
    n_paths = 20_000
    paths = sample_paths(Q, LEVELS, np.array([0.6, -0.3]), n_paths, np.random.default_rng(SEED))
    assert paths.shape == (2, n_paths, horizon)
    # DKW: P(sup_x |F_n(x) - F(x)| > eps) <= 2 exp(-2 n eps^2) ~ 2.5e-4 per (SKU, horizon) at eps = 0.015.
    eps = 0.015
    for i in range(2):
        for h in range(horizon):
            ecdf_at_q = np.mean(paths[i, :, h][:, None] <= Q[i, h][None, :], axis=0)
            assert np.max(np.abs(ecdf_at_q - LV)) < eps


@pytest.mark.parametrize("rho", [0.0, 0.5, 0.9, -0.5])
def test_copula_recovers_the_ar1_rank_correlation(rho: float) -> None:
    horizon = 3
    Q = np.stack([normal_quantiles(100.0, 10.0)] * horizon)[None]
    paths = sample_paths(Q, LEVELS, np.array([rho]), 20_000, np.random.default_rng(SEED))[0]
    for lag in (1, 2):
        latent = rho**lag
        # Spearman correlation of a Gaussian copula with correlation r is (6 / pi) * arcsin(r / 2).
        expected = 6.0 / np.pi * np.arcsin(latent / 2.0)
        observed = stats.spearmanr(paths[:, 0], paths[:, lag]).statistic
        assert observed == pytest.approx(expected, abs=0.025)


def test_rho_one_gives_comonotone_horizons() -> None:
    Q = np.stack([normal_quantiles(10.0, 1.0), normal_quantiles(50.0, 9.0)])[None]
    paths = sample_paths(Q, LEVELS, np.array([1.0]), 500, np.random.default_rng(SEED))[0]
    np.testing.assert_array_equal(np.argsort(paths[:, 0]), np.argsort(paths[:, 1]))


def test_paths_are_floored_at_zero_with_the_lower_tail_mass_at_zero() -> None:
    q = np.linspace(0.0, 14.0, len(LEVELS))
    Q = np.stack([q, q])[None]
    paths = sample_paths(Q, LEVELS, np.array([0.3]), 40_000, np.random.default_rng(SEED))
    assert paths.min() == 0.0
    # Every draw below the first level (0.01) maps to the floored lower tail, so P(X = 0) is 0.01.
    assert np.mean(paths == 0.0) == pytest.approx(0.01, abs=0.003)


def test_point_forecast_gives_constant_paths() -> None:
    Q = np.full((2, 3, len(LEVELS)), 7.0)
    paths = sample_paths(Q, LEVELS, np.zeros(2), 100, np.random.default_rng(SEED))
    assert np.all(paths == 7.0)


def test_sampling_is_reproducible_for_a_seed() -> None:
    Q = np.stack([normal_quantiles(10.0, 2.0)] * 2)[None]
    a = sample_paths(Q, LEVELS, np.array([0.4]), 50, np.random.default_rng(1))
    b = sample_paths(Q, LEVELS, np.array([0.4]), 50, np.random.default_rng(1))
    np.testing.assert_array_equal(a, b)


@pytest.mark.parametrize(
    ("shape", "rho", "n_paths"),
    [((2, 3, len(LEVELS)), [1.2, 0.0], 10), ((2, 3, len(LEVELS)), [0.0], 10), ((3, len(LEVELS)), [0.0], 10)],
)
def test_sample_paths_rejects_invalid_arguments(
    shape: tuple[int, ...], rho: list[float], n_paths: int
) -> None:
    with pytest.raises(ValueError, match=r"rho|shape"):
        sample_paths(np.ones(shape), LEVELS, np.array(rho), n_paths, np.random.default_rng(0))


def test_sample_paths_rejects_zero_paths() -> None:
    with pytest.raises(ValueError, match="n_paths"):
        sample_paths(np.ones((1, 2, len(LEVELS))), LEVELS, np.zeros(1), 0, np.random.default_rng(0))


def test_lag1_autocorrelation_matches_the_hand_computed_estimator() -> None:
    # Centred values -1.5, -0.5, 0.5, 1.5: numerator 0.75 - 0.25 + 0.75 = 1.25, denominator 5, so r = 0.25.
    y = np.array([[1.0, 2.0, 3.0, 4.0]])
    np.testing.assert_allclose(lag1_autocorrelation(y, shrinkage=0.0), [0.25])
    np.testing.assert_allclose(lag1_autocorrelation(y, shrinkage=10.0), [0.25 * 4 / 14])


def test_lag1_autocorrelation_ignores_missing_weeks_before_the_first_sale() -> None:
    y = np.array([[np.nan, np.nan, 1.0, 2.0, 3.0, 4.0], [1.0, 2.0, 3.0, 4.0, np.nan, np.nan]])
    np.testing.assert_allclose(
        lag1_autocorrelation(y), lag1_autocorrelation(np.array([[1.0, 2.0, 3.0, 4.0]]))[0]
    )


def test_lag1_autocorrelation_is_zero_without_variation() -> None:
    y = np.array([[0.0] * 10, [3.0] * 10, [np.nan] * 10])
    np.testing.assert_array_equal(lag1_autocorrelation(y), [0.0, 0.0, 0.0])


def test_lag1_autocorrelation_recovers_a_persistent_dense_series() -> None:
    rng = np.random.default_rng(SEED)
    n, weeks, rho = 50, 120, 0.6
    eps = rng.standard_normal((n, weeks))
    z = np.empty_like(eps)
    z[:, 0] = eps[:, 0]
    for t in range(1, weeks):
        z[:, t] = rho * z[:, t - 1] + np.sqrt(1 - rho**2) * eps[:, t]
    y = 20.0 + 3.0 * z
    estimate = lag1_autocorrelation(y, shrinkage=0.0)
    # The sample ACF is biased down by about (1 + 3 rho) / T = 0.024 at T = 120.
    assert estimate.mean() == pytest.approx(rho - 0.024, abs=0.03)
    shrunk = lag1_autocorrelation(y)
    np.testing.assert_allclose(shrunk, estimate * weeks / (weeks + 10.0))


def test_lag1_autocorrelation_shrinks_sparse_series_harder() -> None:
    dense = np.tile([5.0, 6.0, 7.0, 8.0, 7.0, 6.0], 7)[None]
    sparse = np.zeros((1, 40))
    sparse[0, [3, 4, 20, 21]] = [5.0, 6.0, 7.0, 6.0]
    raw_dense = lag1_autocorrelation(dense, shrinkage=0.0)[0]
    raw_sparse = lag1_autocorrelation(sparse, shrinkage=0.0)[0]
    assert raw_dense > 0.0
    assert raw_sparse > 0.0
    assert lag1_autocorrelation(dense)[0] / raw_dense == pytest.approx(42 / 52)
    assert lag1_autocorrelation(sparse)[0] / raw_sparse == pytest.approx(4 / 14)


@pytest.mark.parametrize(
    ("history", "shrinkage"),
    [(np.array([[1.0, -1.0, 2.0]]), 10.0), (np.array([1.0, 2.0, 3.0]), 10.0), (np.ones((1, 3)), -1.0)],
)
def test_lag1_autocorrelation_rejects_invalid_input(history: np.ndarray, shrinkage: float) -> None:
    with pytest.raises(ValueError, match=r"history|shrinkage"):
        lag1_autocorrelation(history, shrinkage=shrinkage)
