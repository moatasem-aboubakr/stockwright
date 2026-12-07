"""Inference helpers (ARCHITECTURE §3.7; PREREGISTRATION §9)."""

from __future__ import annotations

import numpy as np
import pandas as pd
import pytest
from scipy import stats as sps

from stockwright.ml.stats import clopper_pearson, dm_hln, holm, paired_bootstrap, wilcoxon_holm


def test_bootstrap_is_seeded_and_brackets_the_mean() -> None:
    d = np.random.default_rng(3).normal(0.4, 1.0, 80)
    first = paired_bootstrap(d, n=2000, seed=11)
    assert first == paired_bootstrap(d, n=2000, seed=11)
    assert first != paired_bootstrap(d, n=2000, seed=12)
    assert first.estimate == pytest.approx(d.mean())
    assert first.ci_low < first.estimate < first.ci_high
    # The percentile interval is close to the normal-theory interval for a mean of 80 draws.
    half_width = 1.96 * d.std(ddof=1) / np.sqrt(d.size)
    assert (first.ci_high - first.ci_low) / 2 == pytest.approx(half_width, rel=0.15)


def test_bootstrap_of_a_constant_difference_collapses() -> None:
    result = paired_bootstrap(np.full(30, 0.25), n=500)
    assert result.ci_low == pytest.approx(0.25)
    assert result.ci_high == pytest.approx(0.25)
    assert result.excludes_zero


def test_bootstrap_interval_coverage_in_simulation() -> None:
    """Percentile CIs over 40 skewed units cover the true mean at close to the nominal 95 %."""
    rng = np.random.default_rng(2026)
    true_mean, reps, hits = 1.0, 300, 0
    for rep in range(reps):
        d = rng.gamma(shape=2.0, scale=0.5, size=40)  # mean 1, right-skewed
        result = paired_bootstrap(d, n=1000, seed=rep)
        hits += result.ci_low <= true_mean <= result.ci_high
    assert 0.89 <= hits / reps <= 0.98


@pytest.mark.parametrize("d", [np.array([1.0]), np.array([1.0, np.nan, 2.0]), np.ones((3, 2))])
def test_bootstrap_rejects_bad_input(d: np.ndarray) -> None:
    with pytest.raises(ValueError, match=r"units|finite"):
        paired_bootstrap(d)


def test_holm_hand_example() -> None:
    # sorted: 0.005*4 = 0.02, 0.01*3 = 0.03, 0.03*2 = 0.06, 0.04*1 -> max(0.06, 0.04) = 0.06
    np.testing.assert_allclose(holm(np.array([0.01, 0.04, 0.03, 0.005])), [0.03, 0.06, 0.06, 0.02])


def holm_by_definition(p: np.ndarray) -> np.ndarray:
    """Holm (1979) read off literally: p_(j) is rejected at level a iff p_(i) <= a / (m - i + 1) for every
    i <= j, so its adjusted value is the largest (m - i + 1) p_(i) over i <= j, capped at 1."""
    m = p.size
    ranked = sorted(range(m), key=lambda i: (p[i], i))
    adjusted = np.empty(m)
    for j, index in enumerate(ranked):
        adjusted[index] = min(1.0, max((m - i) * p[ranked[i]] for i in range(j + 1)))
    return adjusted


def test_holm_preserves_ordering_and_matches_the_definition() -> None:
    rng = np.random.default_rng(13)
    for size in rng.integers(1, 30, 200):
        p = np.round(rng.beta(0.5, 2.0, size), 3)  # rounding creates ties
        adjusted = holm(p)
        order = np.argsort(p, kind="stable")
        assert np.all(np.diff(adjusted[order]) >= 0)
        assert np.all(adjusted >= p)
        assert np.all(adjusted <= 1)
        np.testing.assert_allclose(adjusted, holm_by_definition(p))


def test_holm_rejects_invalid_p_values() -> None:
    with pytest.raises(ValueError, match="p-values"):
        holm(np.array([0.5, 1.2]))


def test_wilcoxon_holm_separates_real_and_null_differences() -> None:
    rng = np.random.default_rng(5)
    base = rng.gamma(2.0, 0.5, 60)
    table = pd.DataFrame(
        {
            "good": base,
            "worse": base + 0.3 + rng.normal(0, 0.1, 60),
            "same": base + rng.normal(0, 0.1, 60),
        }
    )
    table.loc[3, "same"] = np.nan
    result = wilcoxon_holm(table)
    rows = {
        (a, b): record
        for a, b, record in zip(result["model_a"], result["model_b"], result.to_dict("records"), strict=True)
    }
    assert rows[("good", "worse")]["reject"]
    assert not rows[("good", "same")]["reject"]
    assert rows[("good", "same")]["n"] == 59
    assert rows[("good", "worse")]["median_diff"] < 0
    direct = sps.wilcoxon(table["good"] - table["worse"])
    assert rows[("good", "worse")]["p_value"] == pytest.approx(direct.pvalue)
    assert (result["p_holm"] >= result["p_value"]).all()
    np.testing.assert_allclose(result["p_holm"], holm(result["p_value"].to_numpy()))


def test_wilcoxon_holm_identical_models_and_bad_tables() -> None:
    table = pd.DataFrame({"a": [1.0, 2.0, 3.0], "b": [1.0, 2.0, 3.0]})
    assert wilcoxon_holm(table)["p_value"].item() == 1.0
    with pytest.raises(ValueError, match="two model columns"):
        wilcoxon_holm(table[["a"]])
    with pytest.raises(ValueError, match="share no unit"):
        wilcoxon_holm(pd.DataFrame({"a": [1.0, np.nan], "b": [np.nan, 2.0]}))


@pytest.mark.parametrize("n", [1, 10, 57])
def test_clopper_pearson_matches_beta_quantiles_and_scipy_exact_interval(n: int) -> None:
    for k in range(n + 1):
        low, high = clopper_pearson(k, n)
        expected_low = sps.beta.ppf(0.025, k, n - k + 1) if k > 0 else 0.0
        expected_high = sps.beta.ppf(0.975, k + 1, n - k) if k < n else 1.0
        exact = sps.binomtest(k, n).proportion_ci(confidence_level=0.95, method="exact")
        for value, beta_quantile, scipy_exact in (
            (low, expected_low, exact.low),
            (high, expected_high, exact.high),
        ):
            assert value == pytest.approx(beta_quantile)
            assert value == pytest.approx(scipy_exact, abs=1e-9)


def test_clopper_pearson_zero_successes_closed_form_and_exact_coverage() -> None:
    assert clopper_pearson(0, 10)[1] == pytest.approx(1 - 0.025 ** (1 / 10))
    n = 25
    intervals = np.array([clopper_pearson(k, n) for k in range(n + 1)])
    for p in np.linspace(0.01, 0.99, 99):
        covered = (intervals[:, 0] <= p) & (p <= intervals[:, 1])
        assert sps.binom.pmf(np.arange(n + 1), n, p)[covered].sum() >= 0.95 - 1e-12


@pytest.mark.parametrize(("k", "n"), [(-1, 5), (6, 5), (0, 0)])
def test_clopper_pearson_rejects_impossible_counts(k: int, n: int) -> None:
    with pytest.raises(ValueError, match=r"k <= n"):
        clopper_pearson(k, n)


def test_dm_hln_with_h1_is_the_one_sample_t_test() -> None:
    d = np.random.default_rng(9).normal(0.2, 1.0, 40)
    result = dm_hln(d, h=1)
    t = sps.ttest_1samp(d, 0.0)
    assert result.statistic == pytest.approx(t.statistic)
    assert result.p_value == pytest.approx(t.pvalue)
    assert not result.variance_truncated


def test_dm_hln_hand_computation_for_h2() -> None:
    d = np.array([0.5, 0.6, 0.9, 0.7, 0.1, -0.1, 0.3, 0.4])  # positively autocorrelated
    t, h = d.size, 2
    c = d - d.mean()
    gamma0, gamma1 = c @ c / t, c[1:] @ c[:-1] / t
    dm = d.mean() / np.sqrt((gamma0 + 2 * gamma1) / t)
    expected = dm * np.sqrt((t + 1 - 2 * h + h * (h - 1) / t) / t)
    result = dm_hln(d, h)
    assert gamma0 + 2 * gamma1 > 0
    assert not result.variance_truncated
    assert result.statistic == pytest.approx(expected)
    assert result.p_value == pytest.approx(2 * sps.t.sf(abs(expected), t - 1))
    less = dm_hln(-d, h, alternative="less")
    assert less.p_value == pytest.approx(result.p_value / 2)
    assert dm_hln(-d, h, alternative="greater").p_value == pytest.approx(1 - result.p_value / 2)


def test_dm_hln_size_under_the_null() -> None:
    """MA(1) loss differentials of 2-step forecasts with zero mean: rejection rate near 5 %."""
    rng = np.random.default_rng(42)
    reps, t, rejections = 2000, 60, 0
    for _ in range(reps):
        e = rng.normal(size=t + 1)
        d = e[1:] + 0.5 * e[:-1]
        rejections += dm_hln(d, h=2).p_value < 0.05
    assert 0.03 <= rejections / reps <= 0.08


def test_dm_hln_detects_a_real_difference() -> None:
    rng = np.random.default_rng(4)
    e = rng.normal(size=61)
    d = 0.8 + e[1:] + 0.5 * e[:-1]
    assert dm_hln(d, h=2, alternative="greater").p_value < 0.01


def test_dm_hln_truncates_a_non_positive_long_run_variance() -> None:
    d = np.tile([1.0, -1.0], 10) + np.linspace(0, 0.1, 20)
    result = dm_hln(d, h=2)
    assert result.variance_truncated
    assert np.isfinite(result.statistic)


@pytest.mark.parametrize(("d", "h"), [(np.ones(10), 1), (np.arange(3.0), 2), (np.arange(10.0), 0)])
def test_dm_hln_rejects_degenerate_input(d: np.ndarray, h: int) -> None:
    with pytest.raises(ValueError, match=r"constant|observations"):
        dm_hln(d, h)
