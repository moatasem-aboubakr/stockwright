"""Probabilistic and point metrics (ARCHITECTURE §3.7; PREREGISTRATION §5)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from scipy import stats as sps

from stockwright.ml.constants import LEVELS, SQL_LEVELS, level_col
from stockwright.ml.metrics import (
    coverage,
    crps_from_quantiles,
    interval_score,
    mase,
    metric_scale,
    pinball,
    pit_values,
    scaled_quantile_loss,
    summarise,
    wape,
    wql,
)

TAU3 = (0.1, 0.5, 0.9)


def test_pinball_hand_values() -> None:
    loss = pinball(np.array([10.0]), np.array([[8.0, 10.0, 13.0]]), TAU3)
    # errors y - q = 2, 0, -3 -> 0.1 * 2, 0, (0.9 - 1) * -3
    np.testing.assert_allclose(loss, [[0.2, 0.0, 0.3]])


def test_scaled_quantile_loss_and_wql_hand_values() -> None:
    y = np.array([10.0, 0.0])
    Q = np.array([[8.0, 10.0, 13.0], [1.0, 1.0, 1.0]])
    # Mean pinball: row 1 (0.2 + 0 + 0.3) / 3 = 1/6; row 2 errors -1 -> (0.9 + 0.5 + 0.1) / 3 = 0.5.
    np.testing.assert_allclose(scaled_quantile_loss(y, Q, TAU3, np.array([2.0, 4.0])), [1 / 6, 0.25])
    assert wql(y, Q, TAU3) == pytest.approx(2 * (1 / 6 + 0.5) / 10)
    assert np.isnan(wql(np.zeros(2), Q, TAU3))


def test_perfect_degenerate_forecast_scores_zero() -> None:
    y = np.array([3.0, 7.0])
    Q = np.repeat(y[:, None], len(LEVELS), axis=1)
    assert np.all(pinball(y, Q, LEVELS) == 0)
    assert np.all(crps_from_quantiles(y, Q, LEVELS) == 0)


@pytest.mark.parametrize("y", [-1.0, 3.0, 7.5])
def test_crps_from_dense_quantiles_matches_the_analytic_normal_crps(y: float) -> None:
    mu, sigma = 3.0, 2.0
    levels = np.linspace(1e-5, 1 - 1e-5, 20_001)
    Q = sps.norm.ppf(levels, mu, sigma)[None, :]
    z = (y - mu) / sigma
    analytic = sigma * (z * (2 * sps.norm.cdf(z) - 1) + 2 * sps.norm.pdf(z) - 1 / np.sqrt(np.pi))
    approx = crps_from_quantiles(np.array([y]), Q, tuple(levels))[0]
    assert approx == pytest.approx(analytic, rel=1e-3)


def test_crps_on_the_product_grid_is_close_but_misses_the_tails() -> None:
    mu, sigma, y = 3.0, 2.0, 3.0
    analytic = sigma * (2 * sps.norm.pdf(0) - 1 / np.sqrt(np.pi))
    coarse = crps_from_quantiles(np.array([y]), sps.norm.ppf(LEVELS, mu, sigma)[None, :], LEVELS)[0]
    assert 0.9 * analytic < coarse < analytic


def test_coverage_and_interval_score_hand_values() -> None:
    y = np.array([12.0, 5.0, 0.0, 10.0])
    lo, hi = np.full(4, 2.0), np.full(4, 10.0)
    np.testing.assert_array_equal(coverage(y, lo, hi), [0.0, 1.0, 0.0, 1.0])
    # width 8 plus 2/alpha times the miss (alpha = 0.2 -> 10 per unit missed)
    np.testing.assert_allclose(interval_score(y, lo, hi, 0.2), [28.0, 8.0, 28.0, 8.0])


@pytest.mark.parametrize(
    ("lo", "hi", "alpha", "message"),
    [(3.0, 2.0, 0.2, "lower bounds"), (1.0, 2.0, 0.0, "alpha"), (1.0, 2.0, 1.0, "alpha")],
)
def test_interval_score_rejects_invalid_input(lo: float, hi: float, alpha: float, message: str) -> None:
    with pytest.raises(ValueError, match=message):
        interval_score(np.array([1.0]), np.array([lo]), np.array([hi]), alpha)


def test_mase_and_wape_hand_values() -> None:
    y, point = np.array([4.0, 0.0, 6.0]), np.array([2.0, 1.0, 6.0])
    np.testing.assert_allclose(mase(y, point, np.array([2.0, 2.0, 4.0])), [1.0, 0.5, 0.0])
    assert wape(y, point) == pytest.approx(3 / 10)
    assert np.isnan(wape(np.zeros(3), point))


@pytest.mark.parametrize(
    ("levels", "Q"),
    [((0.5, 0.1), [[1.0, 2.0]]), ((0.0, 0.5), [[1.0, 2.0]]), (TAU3, [[1.0, 2.0]])],
)
def test_quantile_metrics_validate_levels_and_shapes(levels: tuple[float, ...], Q: list[list[float]]) -> None:
    with pytest.raises(ValueError, match=r"levels|shape"):
        pinball(np.array([1.0]), np.array(Q), levels)


def test_pit_hand_cases() -> None:
    rng = np.random.default_rng(0)
    Q = np.array([[0.0, 10.0, 20.0]])
    assert pit_values(np.array([5.0]), Q, TAU3, rng)[0] == pytest.approx(0.3)  # 0.1 + 0.4 * 5/10
    # Landing on q_2 = 10: the step quantile function takes that value on (τ_1, τ_2] = (0.1, 0.5].
    on_quantile = pit_values(np.full(4000, 10.0), np.repeat(Q, 4000, axis=0), TAU3, rng)
    assert on_quantile.min() >= 0.1
    assert on_quantile.max() <= 0.5
    assert on_quantile.mean() == pytest.approx(0.3, abs=0.01)
    above = pit_values(np.full(500, 25.0), np.repeat(Q, 500, axis=0), TAU3, rng)
    assert above.min() >= 0.9
    assert above.max() <= 1.0
    below = pit_values(np.full(500, -1.0), np.repeat(Q, 500, axis=0), TAU3, rng)
    assert below.min() >= 0.0
    assert below.max() <= 0.1


def test_pit_randomises_over_ties_at_zero_demand() -> None:
    levels = (0.1, 0.2, 0.3, 0.5, 0.9)
    Q = np.repeat([[0.0, 0.0, 0.0, 1.0, 3.0]], 4000, axis=0)
    pit = pit_values(np.zeros(4000), Q, levels, np.random.default_rng(1))
    assert pit.min() >= 0.0
    assert pit.max() <= 0.3
    assert pit.mean() == pytest.approx(0.15, abs=0.01)
    # A tie strictly inside the grid spans from the level below the first tied quantile to the last tied one.
    inner = pit_values(
        np.ones(4000), np.repeat([[0.0, 1.0, 1.0, 1.0, 3.0]], 4000, axis=0), levels, np.random.default_rng(2)
    )
    assert inner.min() >= 0.1
    assert inner.max() <= 0.5
    assert inner.mean() == pytest.approx(0.3, abs=0.01)


@pytest.mark.parametrize("mean", [0.5, 3.0, 30.0])
def test_pit_of_a_calibrated_count_forecaster_has_no_empty_bins(mean: float) -> None:
    # Exact Poisson quantiles are a perfectly calibrated forecast of Poisson demand. Quantiles locate F(y)
    # only to within one level bracket, so a decile can gain or lose up to one bracket's worth of mass for
    # coarse counts, but none may be empty (an earlier tie rule left gaps between consecutive integers and
    # emptied whole deciles).
    rng = np.random.default_rng(11)
    n = 20_000
    y = rng.poisson(mean, n).astype(np.float64)
    Q = np.repeat(sps.poisson.ppf(np.array(LEVELS), mean)[None, :], n, axis=0)
    share = np.histogram(pit_values(y, Q, LEVELS, rng), bins=10, range=(0.0, 1.0))[0] / n
    assert share.min() > 0.05, share
    assert share.max() < 0.25, share


def test_pit_of_calibrated_zero_heavy_counts_is_uniform() -> None:
    # Intermittent demand (mostly zeros, small atoms): bracket errors are small, so the deciles must be flat.
    rng = np.random.default_rng(12)
    n = 20_000
    y = rng.poisson(0.5, n).astype(np.float64)
    Q = np.repeat(sps.poisson.ppf(np.array(LEVELS), 0.5)[None, :], n, axis=0)
    share = np.histogram(pit_values(y, Q, LEVELS, rng), bins=10, range=(0.0, 1.0))[0] / n
    np.testing.assert_allclose(share, 0.1, atol=0.02)


def test_pit_of_a_calibrated_forecaster_is_uniform_across_level_bins() -> None:
    rng = np.random.default_rng(7)
    n = 6000
    mu = rng.normal(10, 3, n)
    y = rng.normal(mu, 2.0)
    Q = sps.norm.ppf(np.array(LEVELS))[None, :] * 2.0 + mu[:, None]
    pit = pit_values(y, Q, LEVELS, rng)
    edges = np.r_[0.0, LEVELS, 1.0]
    observed = np.histogram(pit, bins=edges)[0]
    expected = np.diff(edges) * n
    assert sps.chisquare(observed, expected).pvalue > 0.001


def test_pit_rejects_crossing_quantiles() -> None:
    with pytest.raises(ValueError, match="non-decreasing"):
        pit_values(np.array([1.0]), np.array([[2.0, 1.0, 3.0]]), TAU3, np.random.default_rng(0))


def test_metric_scale_hand_values() -> None:
    weeks = pd.date_range("2011-01-03", periods=4, freq="7D")
    demand = pd.DataFrame(
        {
            "sku": ["A"] * 4 + ["B"] * 3 + ["C"],
            "week": [*weeks, *weeks[:3], weeks[2]],
            "y": [1.0, 3.0, 2.0, 50.0, 5.0, 5.0, 5.0, 4.0],
            "price": 1.0,
            "closed": False,
        }
    )
    scale = metric_scale(demand, weeks[2])
    assert scale["A"] == pytest.approx(1.5)  # |3 - 1|, |2 - 3|; the 50 is after the cutoff
    assert np.isnan(scale["B"])  # constant series: zero scale is undefined
    assert np.isnan(scale["C"])  # a single week has no naive error


def tiny_scored() -> pd.DataFrame:
    row = {"sku": "A", "origin": pd.Timestamp("2011-05-02"), "model": "m", "cls": "smooth", "tenant": "T0"}
    frame = pd.DataFrame([{**row, "h": 1, "y": 10.0, "scale": 2.0}, {**row, "h": 2, "y": 0.0, "scale": 2.0}])
    frame["week"] = frame["origin"] + pd.to_timedelta(frame["h"] * 7, unit="D")
    for q in LEVELS:
        frame[level_col(q)] = [8.0 + 4 * q, 1.0]
    return frame


def test_summarise_hand_values() -> None:
    scored = tiny_scored()
    table = summarise(scored).set_index(["by", "group", "metric"])
    y = scored["y"].to_numpy()
    q50 = scored["q0.5"].to_numpy()
    Q = scored[[level_col(q) for q in SQL_LEVELS]].to_numpy()
    assert table.loc[("overall", "all", "sql"), "value"] == pytest.approx(
        scaled_quantile_loss(y, Q, SQL_LEVELS, np.array([2.0, 2.0])).mean()
    )
    assert table.loc[("overall", "all", "wape"), "value"] == pytest.approx((0.0 + 1.0) / 10.0)
    assert table.loc[("overall", "all", "mase"), "value"] == pytest.approx(np.abs(y - q50).mean() / 2.0)
    assert table.loc[("overall", "all", "coverage_80"), "value"] == pytest.approx(0.5)
    assert table.loc[("h", "2", "coverage_80"), "value"] == 0.0
    assert table["value"].isna()[("h", "2", "wql")]  # all actuals zero in that group
    assert table.loc[("tenant", "T0", "sql"), "n"] == 2
    assert set(table.index.get_level_values("by")) == {"overall", "h", "cls", "tenant"}


def test_summarise_on_the_shared_scored_fixture(scored: pd.DataFrame) -> None:
    table = summarise(scored)
    assert list(table.columns) == ["model", "by", "group", "metric", "value", "n"]
    assert not table.duplicated(["model", "by", "group", "metric"]).any()
    overall = table.loc[table["by"] == "overall"].set_index(["model", "metric"])["value"]
    # The deliberately narrow forecaster under-covers and pays for it in SQL and interval score.
    assert overall[("narrow", "coverage_80")] < overall[("ma_gauss", "coverage_80")] - 0.2
    assert overall[("narrow", "sql")] > overall[("ma_gauss", "sql")]
    assert overall[("narrow", "scaled_interval_score_95")] > overall[("ma_gauss", "scaled_interval_score_95")]
    horizons = table.loc[(table["by"] == "h") & (table["metric"] == "sql") & (table["model"] == "ma_gauss")]
    assert sorted(horizons["group"].astype(int)) == list(range(1, 9))
    per_h_n = horizons["n"].sum()
    overall_n = table.loc[
        (table["by"] == "overall") & (table["metric"] == "sql") & (table["model"] == "ma_gauss"), "n"
    ]
    assert per_h_n == overall_n.item()


def test_summarise_keeps_variant_and_counts_only_finite_scales(scored: pd.DataFrame) -> None:
    scored = pd.concat([scored.assign(variant="none"), scored.assign(variant="global")], ignore_index=True)
    scored.loc[0, "scale"] = np.nan
    table = summarise(scored)
    assert list(table.columns[:2]) == ["model", "variant"]
    sql = table.loc[(table["by"] == "overall") & (table["metric"] == "sql")].set_index(["model", "variant"])[
        "n"
    ]
    wql_n = table.loc[(table["by"] == "overall") & (table["metric"] == "wql")].set_index(
        ["model", "variant"]
    )["n"]
    first = (str(scored.loc[0, "model"]), "none")
    assert sql[first] == wql_n[first] - 1


def test_summarise_requires_the_sql_levels(scored: pd.DataFrame) -> None:
    with pytest.raises(ValueError, match="needs levels"):
        summarise(scored, levels=(0.1, 0.9))
