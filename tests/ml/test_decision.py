"""Lead times, order-up-to levels, the merchant rule, and order proposals with rounding and budgets."""

from __future__ import annotations

from typing import Any

import numpy as np
import pytest

from stockwright.ml.constants import SEED
from stockwright.ml.decision import (
    CostParameters,
    LeadTime,
    ProtectionDemand,
    merchant_order_up_to,
    order_up_to,
    propose_orders,
    protection_demand,
    sample_lead_times,
)


def rng() -> np.random.Generator:
    return np.random.default_rng(SEED)


def costs(n: int, unit_cost: float = 6.0, unit_price: float = 10.0) -> CostParameters:
    return CostParameters(unit_cost=np.full(n, unit_cost), unit_price=np.full(n, unit_price))


def constant_paths(weekly: list[float], n_paths: int = 200) -> np.ndarray:
    return np.tile(np.asarray(weekly, dtype=float), (1, n_paths, 1))


# Lead time ------------------------------------------------------------------------------------------------


@pytest.mark.parametrize(("mean", "cv"), [(1.5, 0.3), (2.5, 0.4), (4.0, 0.5)])
def test_lead_time_pmf_is_a_distribution_on_one_to_six_weeks(mean: float, cv: float) -> None:
    lead_time = LeadTime(mean, cv)
    pmf = lead_time.pmf()
    assert pmf.shape == (6,)
    assert np.all(pmf >= 0.0)
    assert pmf.sum() == pytest.approx(1.0)
    np.testing.assert_array_equal(lead_time.support, np.arange(1, 7))


def test_lead_time_mean_matches_nominal_when_little_mass_is_truncated() -> None:
    assert LeadTime(2.5, 0.4).mean == pytest.approx(2.5, abs=0.08)


def test_truncation_pulls_the_mean_of_long_tailed_profiles_down() -> None:
    import_profile = LeadTime(4.0, 0.5)
    assert import_profile.mean < 4.0
    assert LeadTime(4.0, 0.5, max_weeks=12).mean > import_profile.mean


def test_zero_cv_is_a_deterministic_lead_time() -> None:
    np.testing.assert_array_equal(LeadTime(2.6, 0.0).pmf(), [0, 0, 1, 0, 0, 0])
    np.testing.assert_array_equal(LeadTime(0.2, 0.0).pmf(), [1, 0, 0, 0, 0, 0])
    np.testing.assert_array_equal(LeadTime(9.0, 0.0).pmf(), [0, 0, 0, 0, 0, 1])


def test_lead_time_samples_follow_the_pmf() -> None:
    lead_time = LeadTime(2.5, 0.4)
    draws = lead_time.sample(50_000, rng())
    assert draws.min() >= 1
    assert draws.max() <= 6
    frequencies = np.bincount(draws, minlength=7)[1:] / draws.size
    np.testing.assert_allclose(frequencies, lead_time.pmf(), atol=0.01)


def test_pmf_returns_a_copy() -> None:
    lead_time = LeadTime(2.0, 0.3)
    lead_time.pmf()[:] = 0.0
    assert lead_time.pmf().sum() == pytest.approx(1.0)


@pytest.mark.parametrize(("mean", "cv", "max_weeks"), [(0.0, 0.3, 6), (2.0, -0.1, 6), (2.0, 0.3, 0)])
def test_lead_time_rejects_invalid_parameters(mean: float, cv: float, max_weeks: int) -> None:
    with pytest.raises(ValueError, match=r"mean_weeks|cv|max_weeks"):
        LeadTime(mean, cv, max_weeks)


def test_lead_time_without_mass_in_range_is_refused() -> None:
    with pytest.raises(ValueError, match="no mass"):
        LeadTime(200.0, 0.01).pmf()


def test_per_sku_lead_time_profiles_are_respected() -> None:
    profiles = [LeadTime(1.0, 0.0), LeadTime(4.0, 0.0), LeadTime(1.0, 0.0)]
    draws = sample_lead_times(profiles, 3, 100, rng())
    np.testing.assert_array_equal(draws, np.repeat([[1], [4], [1]], 100, axis=1))
    with pytest.raises(ValueError, match="profiles"):
        sample_lead_times(profiles, 2, 10, rng())


# Order-up-to ----------------------------------------------------------------------------------------------


def test_deterministic_demand_and_lead_time_give_the_exact_order_up_to_level() -> None:
    weekly = [3.0, 5.0, 7.0, 11.0, 13.0, 17.0, 19.0, 23.0]
    result = order_up_to(constant_paths(weekly), LeadTime(2.0, 0.0), 1, 0.9, rng())
    np.testing.assert_array_equal(result.level, [3.0 + 5.0 + 7.0])
    assert not result.extrapolated[0]


def test_stochastic_lead_time_level_is_the_quantile_over_the_sampled_protection_interval() -> None:
    result = order_up_to(constant_paths([4.0] * 8, n_paths=2000), LeadTime(3.0, 0.5), 2, 0.8, rng())
    lead_quantile = np.quantile(result.demand.lead_times[0], 0.8, method="inverted_cdf")
    assert result.level[0] == pytest.approx(4.0 * (2 + lead_quantile))


def test_order_up_to_uses_the_inverse_empirical_cdf() -> None:
    n_paths = 1000
    paths = np.zeros((1, n_paths, 8))
    paths[0, :, 0] = np.arange(1, n_paths + 1)
    for level, expected in [(0.9, 900.0), (0.5, 500.0), (0.0005, 1.0), (0.9995, 1000.0)]:
        result = order_up_to(paths, LeadTime(1.0, 0.0), 1, level, rng())
        assert result.level[0] == expected


def test_order_up_to_is_monotone_in_the_service_level() -> None:
    generator = np.random.default_rng(3)
    paths = generator.gamma(0.8, 5.0, size=(5, 500, 8))
    levels = [0.5, 0.7, 0.8, 0.9, 0.95, 0.98]
    s = np.stack([order_up_to(paths, LeadTime(2.5, 0.4), 1, a, rng()).level for a in levels])
    assert np.all(np.diff(s, axis=0) >= 0.0)
    assert np.all(s[-1] > s[0])


def test_service_level_can_differ_per_sku() -> None:
    generator = np.random.default_rng(4)
    paths = np.repeat(generator.gamma(1.0, 3.0, size=(1, 400, 8)), 2, axis=0)
    result = order_up_to(paths, LeadTime(2.0, 0.0), 1, np.array([0.5, 0.95]), rng())
    assert result.level[1] > result.level[0]


def test_protection_beyond_the_horizon_repeats_the_last_marginal_and_is_flagged() -> None:
    weekly = [1.0, 2.0, 3.0, 4.0]
    result = order_up_to(constant_paths(weekly), LeadTime(5.0, 0.0), 1, 0.5, rng())
    assert result.extrapolated[0]
    assert result.level[0] == pytest.approx(sum(weekly) + 2 * 4.0)


def test_extrapolated_weeks_are_independent_draws_from_the_last_marginal() -> None:
    n_paths = 4000
    generator = np.random.default_rng(5)
    last = generator.exponential(10.0, n_paths)
    paths = np.zeros((1, n_paths, 2))
    paths[0, :, 1] = last
    demand = protection_demand(paths, LeadTime(2.0, 0.0), 2, rng())
    assert demand.extrapolated[0]
    beyond = demand.protection[0] - demand.lead[0]
    # Two extra weeks, each an independent draw from the horizon-2 marginal: mean 2 * 10 and variance 2 * 100.
    assert beyond.mean() == pytest.approx(20.0, rel=0.05)
    assert beyond.var() == pytest.approx(200.0, rel=0.12)
    assert abs(np.corrcoef(beyond, last)[0, 1]) < 0.05


@pytest.mark.parametrize("service_level", [0.0, 1.0, -0.2])
def test_order_up_to_rejects_service_levels_outside_the_open_unit_interval(service_level: float) -> None:
    with pytest.raises(ValueError, match="service_level"):
        order_up_to(constant_paths([1.0] * 8), LeadTime(1.0, 0.0), 1, service_level, rng())


def test_protection_demand_rejects_invalid_paths_and_review_period() -> None:
    with pytest.raises(ValueError, match="non-negative"):
        protection_demand(-constant_paths([1.0] * 8), LeadTime(1.0, 0.0), 1, rng())
    with pytest.raises(ValueError, match="review_period"):
        protection_demand(constant_paths([1.0] * 8), LeadTime(1.0, 0.0), 0, rng())
    with pytest.raises(ValueError, match="shape"):
        protection_demand(np.ones((3, 8)), LeadTime(1.0, 0.0), 1, rng())


# Merchant rule --------------------------------------------------------------------------------------------


def test_merchant_rule_covers_n_weeks_of_the_recent_mean() -> None:
    history = np.array(
        [
            [100.0, 100.0, 1.0, 2.0, 3.0, 4.0, 5.0, 6.0, 7.0, 8.0],
            [np.nan] * 7 + [3.0, 6.0, 9.0],
            [np.nan] * 10,
        ]
    )
    np.testing.assert_allclose(merchant_order_up_to(history, 4.0), [4 * 4.5, 4 * 6.0, 0.0])
    np.testing.assert_allclose(merchant_order_up_to(history, 2.0, lookback_weeks=2)[:2], [15.0, 15.0])


@pytest.mark.parametrize(
    ("history", "cover", "lookback"),
    [(np.ones((1, 4)), 0.0, 8), (np.ones((1, 4)), 2.0, 0), (np.ones(4), 2.0, 8), (-np.ones((1, 4)), 2.0, 8)],
)
def test_merchant_rule_rejects_invalid_arguments(history: np.ndarray, cover: float, lookback: int) -> None:
    with pytest.raises(ValueError, match=r"cover_weeks|lookback_weeks|history"):
        merchant_order_up_to(history, cover, lookback)


# Order proposals ------------------------------------------------------------------------------------------


def deterministic_demand(n: int, lead: float = 2.0, cycle: float = 1.0) -> ProtectionDemand:
    return ProtectionDemand(
        lead=np.full((n, 10), lead),
        protection=np.full((n, 10), lead + cycle),
        lead_times=np.ones((n, 10), dtype=np.int64),
        review_period=1,
        extrapolated=np.zeros(n, dtype=bool),
    )


@pytest.mark.parametrize(
    ("target", "position", "moq", "case_pack", "expected"),
    [
        (17.2, 10.0, 0, 1, 8),
        (17.0, 10.0, 0, 1, 7),
        (17.2, 10.0, 0, 6, 12),
        (17.2, 10.0, 20, 6, 24),
        (17.2, 10.0, 20, 1, 20),
        (12.0, 12.0, 20, 6, 0),
        (5.0, 9.0, 0, 1, 0),
        (5.0, -3.0, 0, 4, 8),
    ],
)
def test_orders_are_rounded_up_to_whole_units_moq_and_case_packs(
    target: float, position: float, moq: int, case_pack: int, expected: int
) -> None:
    plan = propose_orders(
        np.array([target]),
        np.array([position]),
        deterministic_demand(1),
        costs=costs(1),
        moq=moq,
        case_pack=case_pack,
    )
    assert plan.quantity.tolist() == [expected]
    assert plan.unconstrained_quantity.tolist() == [expected]
    assert not plan.budget_binding


def test_expected_outcomes_for_deterministic_demand_are_exact() -> None:
    # Lead-time demand 2, cycle demand 2, position 2. Ordering 2 (y = 4) serves the whole cycle and holds
    # ((4 - 2) + (4 - 4)) / 2 = 1 unit on average; ordering 1 (y = 3) serves half of it, holds
    # ((3 - 2) + 0) / 2 = 0.5 units and loses one sale.
    economics = CostParameters(unit_cost=np.array([5.2, 5.2]), unit_price=np.array([8.0, 8.0]))
    demand = deterministic_demand(2, lead=2.0, cycle=2.0)
    plan = propose_orders(np.array([4.0, 3.0]), np.array([2.0, 2.0]), demand, costs=economics)
    weekly_holding = 0.25 * 5.2 / 52.0
    assert plan.quantity.tolist() == [2, 1]
    np.testing.assert_allclose(plan.expected_fill_rate, [1.0, 0.5])
    np.testing.assert_allclose(plan.expected_holding_cost, [1.0 * weekly_holding, 0.5 * weekly_holding])
    np.testing.assert_allclose(plan.expected_lost_sales_cost, [0.0, 2.8])
    np.testing.assert_allclose(plan.order_cost, [10.4, 5.2])


def test_sku_without_expected_demand_has_full_fill_rate() -> None:
    plan = propose_orders(np.array([0.0]), np.array([0.0]), deterministic_demand(1, 0.0, 0.0), costs=costs(1))
    assert plan.expected_fill_rate.tolist() == [1.0]


def random_instance(
    seed: int, n: int, n_paths: int = 300
) -> tuple[np.ndarray, np.ndarray, ProtectionDemand, CostParameters]:
    generator = np.random.default_rng(seed)
    paths = generator.gamma(0.7, generator.uniform(1.0, 6.0, size=(n, 1, 1)), size=(n, n_paths, 8))
    result = order_up_to(paths, LeadTime(2.0, 0.4), 1, 0.9, generator)
    position = np.floor(generator.uniform(0.0, 0.5, n) * result.level)
    economics = CostParameters(
        unit_cost=generator.uniform(1.0, 9.0, n), unit_price=generator.uniform(10.0, 20.0, n)
    )
    return result.level, position, result.demand, economics


@pytest.mark.parametrize("seed", range(6))
def test_budget_is_never_exceeded_and_orders_stay_feasible(seed: int) -> None:
    level, position, demand, economics = random_instance(seed, n=12)
    moq = np.random.default_rng(seed).integers(0, 8, 12)
    pack = np.random.default_rng(seed + 100).integers(1, 5, 12)
    full = propose_orders(level, position, demand, costs=economics, moq=moq, case_pack=pack)
    for fraction in (0.0, 0.1, 0.35, 0.7):
        budget = fraction * full.total_cost
        plan = propose_orders(
            level, position, demand, costs=economics, moq=moq, case_pack=pack, budget=budget
        )
        assert plan.total_cost <= budget + 1e-9
        assert np.all(plan.quantity >= 0)
        assert np.all(plan.quantity <= plan.unconstrained_quantity)
        ordered = plan.quantity > 0
        assert np.all(plan.quantity[ordered] % pack[ordered] == 0)
        assert np.all(plan.quantity[ordered] >= moq[ordered])
        assert plan.budget_binding == (fraction < 1.0 and full.total_cost > 0)


def test_budget_above_the_unconstrained_cost_changes_nothing() -> None:
    level, position, demand, economics = random_instance(11, n=6)
    full = propose_orders(level, position, demand, costs=economics)
    capped = propose_orders(level, position, demand, costs=economics, budget=full.total_cost * 2)
    np.testing.assert_array_equal(capped.quantity, full.quantity)
    assert not capped.budget_binding


def served_by_sku(quantity: np.ndarray, position: np.ndarray, demand: ProtectionDemand) -> np.ndarray:
    """Expected units served per SKU when ordering exactly ``quantity`` (whole units, no MOQ or packs)."""
    plan = propose_orders(position + quantity, position, demand, costs=costs(position.size))
    np.testing.assert_array_equal(plan.quantity, quantity)
    served: np.ndarray = plan.expected_fill_rate * demand.cycle_demand
    return served


def brute_force_best(
    position: np.ndarray,
    demand: ProtectionDemand,
    options: list[list[int]],
    unit_cost: np.ndarray,
    budget: float,
) -> float:
    """Exhaustive optimum of the separable problem: served units are additive across SKUs."""
    depth = max(len(o) for o in options)
    table = np.array([[o[min(k, len(o) - 1)] for o in options] for k in range(depth)], dtype=float)
    served = np.array([served_by_sku(row, position, demand) for row in table])
    total_served = np.zeros(())
    total_cost = np.zeros(())
    for i, sku_options in enumerate(options):
        total_served = np.add.outer(total_served, served[: len(sku_options), i])
        total_cost = np.add.outer(total_cost, np.asarray(sku_options, dtype=float) * unit_cost[i])
    return float(total_served[total_cost <= budget + 1e-9].max())


def test_greedy_matches_brute_force_with_unit_increments_of_equal_cost() -> None:
    # Lead-time demand is zero, so units served E[min(D, y)] is concave and each unit costs the same: the
    # greedy is exactly optimal here.
    generator = np.random.default_rng(21)
    n, n_paths = 3, 400
    protection = generator.poisson([[2.0], [4.0], [6.0]], size=(n, n_paths)).astype(float)
    demand = ProtectionDemand(
        lead=np.zeros((n, n_paths)),
        protection=protection,
        lead_times=np.ones((n, n_paths), dtype=np.int64),
        review_period=1,
        extrapolated=np.zeros(n, dtype=bool),
    )
    position = np.zeros(n)
    target = np.array([5.0, 7.0, 9.0])
    economics = costs(n, unit_cost=1.0)
    for budget in (0.0, 3.0, 6.0, 10.0, 15.0):
        plan = propose_orders(target, position, demand, costs=economics, budget=budget)
        greedy = served_by_sku(plan.quantity, position, demand).sum()
        options = [list(range(int(t) + 1)) for t in target]
        best = brute_force_best(position, demand, options, economics.unit_cost, budget)
        assert greedy == pytest.approx(best, abs=1e-9)


@pytest.mark.parametrize("seed", range(4))
def test_greedy_is_within_one_segment_of_the_optimum_with_lumpy_moqs(seed: int) -> None:
    level, position, demand, economics = random_instance(seed + 40, n=3, n_paths=200)
    moq = np.array([4, 0, 3])
    pack = np.array([2, 3, 1])
    full = propose_orders(level, position, demand, costs=economics, moq=moq, case_pack=pack)
    budget = 0.5 * full.total_cost
    plan = propose_orders(level, position, demand, costs=economics, moq=moq, case_pack=pack, budget=budget)
    greedy = served_by_sku(plan.quantity, position, demand).sum()
    options = [
        [0, *range(int(np.ceil(max(m, 1) / p) * p), int(q) + 1, int(p))]
        for m, p, q in zip(moq, pack, full.unconstrained_quantity, strict=True)
    ]
    best = brute_force_best(position, demand, options, economics.unit_cost, budget)
    # Any single hull segment gains at most the SKU's whole unconstrained order.
    full_gain = served_by_sku(full.unconstrained_quantity, position, demand) - served_by_sku(
        np.zeros(3, dtype=np.int64), position, demand
    )
    max_segment_gain = float(full_gain.max())
    assert greedy <= best + 1e-9
    assert greedy >= best - max_segment_gain - 1e-9


def test_budget_short_of_a_lumped_hull_segment_still_buys_the_affordable_part() -> None:
    # Lead-time demand 10 and protection demand 15, both certain, from an empty position: nothing ordered up
    # to 10 units serves this cycle, so the hull of served units is one 15-unit segment. A budget of 14 must
    # still buy 14 units (4 served) rather than closing the SKU with nothing.
    demand = deterministic_demand(1, lead=10.0, cycle=5.0)
    economics = costs(1, unit_cost=1.0, unit_price=2.0)
    plan = propose_orders(np.array([15.0]), np.zeros(1), demand, costs=economics, budget=14.0)
    assert plan.quantity.tolist() == [14]
    np.testing.assert_allclose(plan.expected_fill_rate, [4.0 / 5.0])
    nothing_useful = propose_orders(np.array([15.0]), np.zeros(1), demand, costs=economics, budget=10.0)
    assert nothing_useful.quantity.tolist() == [0]


def test_partial_segment_competes_at_its_own_slope() -> None:
    # SKU 0 has the lumped curve above (hull slope 5/15 per unit); SKU 1 serves one unit per unit bought up to
    # 3 units. With 14 to spend, SKU 1's three units (slope 1) go first, then the 11 left buy the best part of
    # SKU 0's segment: 11 units serving 1.
    demand = ProtectionDemand(
        lead=np.array([[10.0] * 10, [0.0] * 10]),
        protection=np.array([[15.0] * 10, [3.0] * 10]),
        lead_times=np.ones((2, 10), dtype=np.int64),
        review_period=1,
        extrapolated=np.zeros(2, dtype=bool),
    )
    plan = propose_orders(
        np.array([15.0, 3.0]), np.zeros(2), demand, costs=costs(2, unit_cost=1.0, unit_price=2.0), budget=14.0
    )
    assert plan.quantity.tolist() == [11, 3]
    assert plan.total_cost == 14.0


def test_greedy_matches_brute_force_on_a_single_lumped_sku() -> None:
    # One SKU: the optimum is the largest affordable order, which the greedy must find at every budget.
    generator = np.random.default_rng(31)
    lead = generator.poisson(8.0, size=(1, 400)).astype(float)
    demand = ProtectionDemand(
        lead=lead,
        protection=lead + generator.poisson(3.0, size=(1, 400)),
        lead_times=np.ones((1, 400), dtype=np.int64),
        review_period=1,
        extrapolated=np.zeros(1, dtype=bool),
    )
    economics = costs(1, unit_cost=1.0)
    for budget in range(15):
        plan = propose_orders(np.array([14.0]), np.zeros(1), demand, costs=economics, budget=float(budget))
        best = brute_force_best(np.zeros(1), demand, [list(range(15))], economics.unit_cost, float(budget))
        assert served_by_sku(plan.quantity, np.zeros(1), demand).sum() == pytest.approx(best, abs=1e-12)


def test_greedy_prefers_the_higher_marginal_fill_per_currency_unit() -> None:
    # Identical demand; SKU 1 costs four times as much per unit, so a tight budget goes to SKU 0 first.
    demand = deterministic_demand(2, lead=0.0, cycle=5.0)
    economics = CostParameters(unit_cost=np.array([1.0, 4.0]), unit_price=np.array([10.0, 10.0]))
    plan = propose_orders(np.array([5.0, 5.0]), np.zeros(2), demand, costs=economics, budget=9.0)
    assert plan.quantity.tolist() == [5, 1]


@pytest.mark.parametrize(
    ("kwargs", "match"),
    [
        ({"budget": -1.0}, "budget"),
        ({"moq": 1.5}, "moq"),
        ({"case_pack": 0}, "case_pack"),
    ],
)
def test_propose_orders_rejects_invalid_constraints(kwargs: dict[str, Any], match: str) -> None:
    with pytest.raises(ValueError, match=match):
        propose_orders(np.array([5.0]), np.array([0.0]), deterministic_demand(1), costs=costs(1), **kwargs)


def test_propose_orders_rejects_mismatched_shapes() -> None:
    with pytest.raises(ValueError, match="shape"):
        propose_orders(np.array([5.0, 1.0]), np.array([0.0]), deterministic_demand(1), costs=costs(1))
    with pytest.raises(ValueError, match="SKUs"):
        propose_orders(np.array([5.0]), np.array([0.0]), deterministic_demand(1), costs=costs(2))


@pytest.mark.parametrize(("unit_cost", "unit_price"), [(0.0, 1.0), (5.0, 4.0), (np.nan, 4.0)])
def test_cost_parameters_reject_invalid_economics(unit_cost: float, unit_price: float) -> None:
    with pytest.raises(ValueError, match=r"unit_cost|unit_price"):
        CostParameters(unit_cost=np.array([unit_cost]), unit_price=np.array([unit_price]))
