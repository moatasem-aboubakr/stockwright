"""Promotion gate: decisions, alpha spending, A/A false-promotion rate and power."""

from __future__ import annotations

import numpy as np
import pytest

from stockwright.ml.constants import SEED
from stockwright.ml.gate import aa_replay, alpha_at_look, gate_test, power_curve


def equal_arms(seed: int, n_origins: int = 24, n_skus: int = 40) -> tuple[np.ndarray, np.ndarray]:
    """Two equally good models: SKU-specific loss scale, independent multiplicative noise per arm."""
    generator = np.random.default_rng(seed)
    scale = np.exp(generator.normal(0.0, 0.5, n_skus))
    noise_a = np.exp(0.3 * generator.standard_normal((n_origins, n_skus)))
    noise_b = np.exp(0.3 * generator.standard_normal((n_origins, n_skus)))
    return scale * noise_a, scale * noise_b


def test_alpha_spending_never_exceeds_alpha() -> None:
    for alpha in (0.05, 0.1):
        spent = np.cumsum([alpha_at_look(alpha, k) for k in range(1, 60)])
        assert np.all(spent <= alpha)
        assert spent[-1] == pytest.approx(alpha)
    assert alpha_at_look(0.05, 1) == 0.025
    assert alpha_at_look(0.05, 3) == 0.05 / 8


@pytest.mark.parametrize(("alpha", "look"), [(0.05, 0), (0.0, 1), (1.0, 2)])
def test_alpha_spending_rejects_invalid_arguments(alpha: float, look: int) -> None:
    with pytest.raises(ValueError, match=r"alpha|look"):
        alpha_at_look(alpha, look)


def test_too_few_origins_is_insufficient_data() -> None:
    a, b = equal_arms(0, n_origins=6)
    result = gate_test(a[:5], 0.5 * b[:5], look=1, block=3)
    assert result.decision == "insufficient_data"
    assert np.isnan(result.p_value)
    assert result.n_origins == 5
    assert result.statistic == pytest.approx(float(np.mean(a[:5] - 0.5 * b[:5])))
    with_two_blocks = gate_test(a, 0.5 * b, look=1, block=3, n_boot=200)
    assert with_two_blocks.decision == "keep"
    assert 0.0 < with_two_blocks.p_value <= 1.0


def test_two_blocks_are_too_few_to_promote_but_three_suffice_for_a_clear_effect() -> None:
    # With k = 2 blocks, a resample draws one above-centre block twice with probability >= (T - b + 1)**-2,
    # and those count as +inf pivots: p >= 1/16 at T = 6 and >= 1/36 at T = 8, both above alpha_1 = 0.025.
    a, b = equal_arms(11, n_origins=9)
    for n_origins, expected in [(6, "keep"), (8, "keep"), (9, "promote")]:
        result = gate_test(a[:n_origins], 0.5 * b[:n_origins], look=1, n_boot=4000)
        assert result.decision == expected
        if n_origins < 9:
            assert result.p_value >= (n_origins - 3 + 1) ** -2.0 - 0.01


def test_clearly_better_challenger_is_promoted() -> None:
    a, b = equal_arms(1)
    result = gate_test(a, 0.7 * b, look=1, n_boot=2000)
    assert result.decision == "promote"
    assert result.p_value <= result.alpha_k
    assert result.statistic > 0.0
    assert result.ci[0] > 0.0
    assert result.ci[0] < result.statistic < result.ci[1]


def test_worse_challenger_is_kept() -> None:
    a, b = equal_arms(2)
    result = gate_test(a, 1.3 * b, look=1, n_boot=2000)
    assert result.decision == "keep"
    assert result.p_value > 0.5
    assert result.ci[1] < 0.0


def test_equal_block_means_bypass_the_two_block_floor() -> None:
    # The documented exception to the small-T floor (gate.py docstring, ADR-0006): with every block mean equal
    # there is nothing to bootstrap and the sign decides, so a constant improvement promotes even at T = 6.
    for n_origins in (6, 7):
        champion, challenger = np.full((n_origins, 2), 2.0), np.ones((n_origins, 2))
        result = gate_test(champion, challenger, look=1, n_boot=500)
        assert result.decision == "promote"
        assert result.p_value == pytest.approx(1.0 / 501)


def test_identical_models_are_never_promoted() -> None:
    a, _ = equal_arms(3)
    result = gate_test(a, a.copy(), look=1, n_boot=500)
    assert result.decision == "keep"
    assert result.p_value == 1.0
    assert result.ci == (0.0, 0.0)


def test_later_looks_need_stronger_evidence() -> None:
    a, b = equal_arms(4)
    challenger = 0.85 * b
    first = gate_test(a, challenger, look=1, n_boot=2000)
    tenth = gate_test(a, challenger, look=10, n_boot=2000)
    assert first.p_value == tenth.p_value
    assert tenth.alpha_k == first.alpha_k / 2**9
    assert first.decision == "promote"
    assert tenth.decision == "keep"


def test_gate_is_reproducible_for_a_seed() -> None:
    a, b = equal_arms(5)
    assert gate_test(a, 0.95 * b, look=1, seed=7, n_boot=300) == gate_test(
        a, 0.95 * b, look=1, seed=7, n_boot=300
    )


def test_unscored_cells_are_excluded_pairwise() -> None:
    a, b = equal_arms(6, n_skus=10)
    a_missing = a.copy()
    a_missing[:, 0] = np.nan
    with_nan = gate_test(a_missing, 0.9 * b, look=1, n_boot=300)
    without = gate_test(a[:, 1:], 0.9 * b[:, 1:], look=1, n_boot=300)
    assert with_nan.statistic == pytest.approx(without.statistic, rel=1e-12)
    assert with_nan.p_value == without.p_value
    assert with_nan.ci == pytest.approx(without.ci, rel=1e-9)


@pytest.mark.parametrize(
    ("champion", "challenger", "match"),
    [
        (np.ones((6, 3)), np.ones((6, 2)), "shape"),
        (np.ones(6), np.ones(6), "shape"),
        (np.full((6, 2), np.inf), np.ones((6, 2)), "finite"),
        (np.vstack([np.ones((5, 2)), [[np.nan, np.nan]]]), np.ones((6, 2)), "at least one SKU"),
    ],
)
def test_gate_rejects_invalid_loss_matrices(champion: np.ndarray, challenger: np.ndarray, match: str) -> None:
    with pytest.raises(ValueError, match=match):
        gate_test(champion, challenger, look=1)


def test_aa_replay_reports_a_clopper_pearson_interval() -> None:
    a, _ = equal_arms(7)
    # Identical arms never produce a promotion; the 95 % upper bound for 0/500 is 1 - 0.025**(1/500).
    result = aa_replay(a, a.copy(), 500, np.random.default_rng(SEED), n_boot=50)
    assert result.promotions == 0
    assert result.rate == 0.0
    assert result.ci[0] == 0.0
    assert result.ci[1] == pytest.approx(1.0 - 0.025 ** (1 / 500))
    assert result.p_values.shape == (500,)


def pooled_aa_rate(n_datasets: int, replays: int, n_boot: int) -> tuple[int, int]:
    promotions = 0
    for k in range(n_datasets):
        a, b = equal_arms(1000 + k)
        result = aa_replay(a, b, replays, np.random.default_rng(SEED + k), look=1, n_boot=n_boot)
        assert result.ci[0] <= result.rate <= result.ci[1]
        promotions += result.promotions
    return promotions, n_datasets * replays


def assert_rate_within_alpha(promotions: int, trials: int, alpha_k: float) -> None:
    # One-sided Monte Carlo tolerance of three binomial standard errors around the nominal level.
    tolerance = 3.0 * np.sqrt(alpha_k * (1.0 - alpha_k) / trials)
    assert promotions / trials <= alpha_k + tolerance


def test_aa_false_promotion_rate_is_within_alpha() -> None:
    promotions, trials = pooled_aa_rate(n_datasets=10, replays=40, n_boot=299)
    assert_rate_within_alpha(promotions, trials, alpha_at_look(0.05, 1))


@pytest.mark.slow
def test_aa_false_promotion_rate_is_within_alpha_large() -> None:
    promotions, trials = pooled_aa_rate(n_datasets=25, replays=100, n_boot=999)
    assert_rate_within_alpha(promotions, trials, alpha_at_look(0.05, 1))


def test_power_increases_with_the_injected_improvement() -> None:
    a, b = equal_arms(8)
    improvements = [0.0, 0.02, 0.05, 0.1, 0.2]
    curve = power_curve(a, b, improvements, 60, np.random.default_rng(SEED), n_boot=299)
    assert np.all(np.diff(curve.power) >= 0.0)
    assert curve.power[-1] >= 0.95
    assert curve.power[0] <= 0.1
    assert curve.ci.shape == (5, 2)
    assert np.all((curve.ci[:, 0] <= curve.power) & (curve.power <= curve.ci[:, 1]))
    # Improvement 0 is the A/A replay with the same swaps and bootstrap streams.
    aa = aa_replay(a, b, 60, np.random.default_rng(SEED), n_boot=299)
    assert curve.promotions[0] == aa.promotions


@pytest.mark.parametrize("improvements", [[], [-0.1], [1.0]])
def test_power_curve_rejects_invalid_improvements(improvements: list[float]) -> None:
    a, b = equal_arms(9)
    with pytest.raises(ValueError, match="improvements"):
        power_curve(a, b, improvements, 5, np.random.default_rng(0), n_boot=50)


def test_replay_harness_rejects_invalid_arguments() -> None:
    a, b = equal_arms(10)
    with pytest.raises(ValueError, match="n_replays"):
        aa_replay(a, b, 0, np.random.default_rng(0))
    with pytest.raises(ValueError, match="shape"):
        aa_replay(a, b[:, :5], 10, np.random.default_rng(0))
