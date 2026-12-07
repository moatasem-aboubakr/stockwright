"""Lost-sales replay: a hand-worked example, conservation invariants, lead-time handling, and frontiers."""

from __future__ import annotations

from typing import Any

import numpy as np
import pytest

from stockwright.ml.constants import SEED
from stockwright.ml.decision import CostParameters, LeadTime, merchant_order_up_to
from stockwright.ml.simulate import (
    Frontier,
    PolicyState,
    ReplayResult,
    compare_at_matched_inventory,
    frontier,
    replay,
)


def rng() -> np.random.Generator:
    return np.random.default_rng(SEED)


def costs(n: int) -> CostParameters:
    return CostParameters(unit_cost=np.full(n, 6.0), unit_price=np.full(n, 10.0))


def test_hand_worked_five_week_example() -> None:
    # S = 10 every week, lead time 1 (an order placed at the end of week t is received at the start of t + 2),
    # starting with 10 on hand.
    #   week  receive  on hand  demand  served  lost  end on hand  on order  order
    #   0     0        10       4       4       0     6            0         4
    #   1     0        6        6       6       0     0            4         6
    #   2     4        4        3       3       0     1            6         3
    #   3     6        7        8       7       1     0            3         7
    #   4     3        3        2       2       0     1            7         2
    economics = CostParameters(unit_cost=np.array([6.0]), unit_price=np.array([10.0]), holding_rate=0.26)
    result = replay(
        np.full((1, 5), 10.0),
        np.array([[4.0, 6.0, 3.0, 8.0, 2.0]]),
        LeadTime(1.0, 0.0),
        rng(),
        costs=economics,
    )
    np.testing.assert_array_equal(result.received, [[0, 0, 4, 6, 3]])
    np.testing.assert_array_equal(result.on_hand, [[6, 0, 1, 0, 1]])
    np.testing.assert_array_equal(result.orders, [[4, 6, 3, 7, 2]])
    assert result.initial_on_hand.tolist() == [10.0]
    assert result.demanded.tolist() == [23.0]
    assert result.served.tolist() == [22.0]
    assert result.lost.tolist() == [1.0]
    assert result.fill_rate[0] == pytest.approx(22 / 23)
    assert result.stockout_weeks.tolist() == [1]
    assert result.cycle_service_level.tolist() == [pytest.approx(0.8)]
    assert result.average_on_hand.tolist() == [pytest.approx(1.6)]
    assert result.on_order_end.tolist() == [9.0]
    # Holding: 0.26 * 6 / 52 = 0.03 per unit-week over 8 unit-weeks; lost margin: 1 unit at 4.
    assert result.holding_cost[0] == pytest.approx(0.24)
    assert result.lost_margin_cost[0] == pytest.approx(4.0)


def random_replay(seed: int, lead_time: LeadTime | list[LeadTime]) -> tuple[np.ndarray, ReplayResult]:
    generator = np.random.default_rng(seed)
    n, weeks = 30, 40
    demand = generator.poisson(generator.uniform(0.2, 8.0, size=(n, 1)), size=(n, weeks)).astype(float)
    demand[0] = 0.0
    levels = generator.uniform(0.0, 40.0, size=(n, weeks))
    return demand, replay(levels, demand, lead_time, generator, costs=costs(n))


@pytest.mark.parametrize("seed", range(4))
def test_replay_conserves_units(seed: int) -> None:
    demand, result = random_replay(seed, LeadTime(3.0, 0.6))
    np.testing.assert_allclose(result.served + result.lost, result.demanded)
    np.testing.assert_allclose(result.demanded, demand.sum(axis=1))
    assert np.all(result.on_hand >= 0.0)
    assert np.all(result.orders >= 0.0)
    np.testing.assert_array_equal(result.orders, np.round(result.orders))
    # Pipeline accounting: everything that entered the system was sold, is on the shelf, or is in transit.
    np.testing.assert_allclose(
        result.initial_on_hand + result.units_ordered,
        result.served + result.on_hand[:, -1] + result.on_order_end,
    )
    np.testing.assert_allclose(result.received.sum(axis=1), result.units_ordered - result.on_order_end)


def test_weekly_service_is_never_more_than_demand_or_stock() -> None:
    demand, result = random_replay(7, LeadTime(2.0, 0.5))
    lost_weeks = result.stockout_weeks
    assert np.all(lost_weeks <= demand.shape[1])
    np.testing.assert_allclose(result.cycle_service_level, 1.0 - lost_weeks / demand.shape[1])
    # A SKU loses sales only in weeks where its shelf ends empty.
    assert np.all((result.on_hand == 0.0).sum(axis=1) >= lost_weeks)


def test_fill_rate_is_undefined_without_demand() -> None:
    _, result = random_replay(1, LeadTime(2.0, 0.3))
    assert np.isnan(result.fill_rate[0])
    assert np.all((result.fill_rate[1:] >= 0.0) & (result.fill_rate[1:] <= 1.0))


def test_orders_arrive_after_their_lead_time_with_several_outstanding() -> None:
    profiles = [LeadTime(1.0, 0.0), LeadTime(3.0, 0.0)]
    weeks = 12
    demand = np.full((2, weeks), 5.0)
    result = replay(np.full((2, weeks), 30.0), demand, profiles, rng(), costs=costs(2))
    for i, lead in enumerate((1, 3)):
        np.testing.assert_array_equal(result.received[i, lead + 1 :], result.orders[i, : weeks - lead - 1])
        assert np.all(result.received[i, : lead + 1] == 0.0)
    # After each review the orders of the last L + 1 weeks (this week's included) are in transit.
    assert result.on_order_end[1] == 4 * 5.0
    assert result.on_order_end[0] == 2 * 5.0


def test_stochastic_lead_times_are_common_random_numbers_for_equal_seeds() -> None:
    _, first = random_replay(3, LeadTime(3.0, 0.6))
    _, second = random_replay(3, LeadTime(3.0, 0.6))
    np.testing.assert_array_equal(first.received, second.received)
    np.testing.assert_array_equal(first.on_hand, second.on_hand)


def test_callback_policy_matches_the_equivalent_precomputed_levels() -> None:
    generator = np.random.default_rng(9)
    n, weeks = 6, 20
    demand = generator.poisson(4.0, size=(n, weeks)).astype(float)
    start = np.full(n, 12.0)
    seen_weeks: list[int] = []

    def rule(state: PolicyState) -> np.ndarray:
        seen_weeks.append(state.week)
        assert state.demand_observed.shape == (n, state.week + 1)
        return merchant_order_up_to(state.demand_observed, 3.0, lookback_weeks=4)

    via_callback = replay(rule, demand, LeadTime(2.0, 0.4), rng(), costs=costs(n), initial_on_hand=start)
    levels = np.stack([merchant_order_up_to(demand[:, : t + 1], 3.0, 4) for t in range(weeks)], axis=1)
    via_array = replay(levels, demand, LeadTime(2.0, 0.4), rng(), costs=costs(n), initial_on_hand=start)
    assert seen_weeks == list(range(weeks))
    np.testing.assert_array_equal(via_callback.orders, via_array.orders)
    np.testing.assert_array_equal(via_callback.on_hand, via_array.on_hand)


def test_callback_cannot_modify_the_demand_it_observes() -> None:
    demand = np.ones((1, 3))

    def tamper(state: PolicyState) -> np.ndarray:
        state.demand_observed[0, -1] = 100.0
        return np.zeros(1)

    with pytest.raises(ValueError, match="read-only"):
        replay(tamper, demand, LeadTime(1.0, 0.0), rng(), costs=costs(1), initial_on_hand=np.zeros(1))
    assert demand[0, -1] == 1.0


@pytest.mark.parametrize(
    ("policy", "demand", "initial", "match"),
    [
        (np.ones((1, 3)), -np.ones((1, 3)), None, "demand_actual"),
        (np.ones((1, 2)), np.ones((1, 3)), None, "order-up-to levels"),
        (np.full((1, 3), np.nan), np.ones((1, 3)), None, "finite"),
        (np.ones((1, 3)), np.ones((1, 3)), np.array([-1.0]), "initial_on_hand"),
        (lambda state: np.ones(1), np.ones((1, 3)), None, "initial_on_hand is required"),
    ],
)
def test_replay_rejects_invalid_inputs(
    policy: Any, demand: np.ndarray, initial: np.ndarray | None, match: str
) -> None:
    with pytest.raises(ValueError, match=match):
        replay(policy, demand, LeadTime(1.0, 0.0), rng(), costs=costs(1), initial_on_hand=initial)


def test_callback_output_shape_is_checked() -> None:
    with pytest.raises(ValueError, match="order-up-to levels"):
        replay(
            lambda state: np.ones(2),
            np.ones((1, 3)),
            LeadTime(1.0, 0.0),
            rng(),
            costs=costs(1),
            initial_on_hand=np.zeros(1),
        )


def test_costs_must_cover_every_sku() -> None:
    with pytest.raises(ValueError, match="SKUs"):
        replay(np.ones((2, 3)), np.ones((2, 3)), LeadTime(1.0, 0.0), rng(), costs=costs(1))


# Frontier and matched-inventory comparison -----------------------------------------------------------------


def sweep(multipliers: list[float]) -> tuple[np.ndarray, list[ReplayResult]]:
    generator = np.random.default_rng(13)
    n, weeks = 25, 30
    rates = generator.uniform(0.5, 6.0, size=(n, 1))
    demand = generator.poisson(rates, size=(n, weeks)).astype(float)
    results = [
        replay(np.repeat(m * rates, weeks, axis=1), demand, LeadTime(2.0, 0.4), rng(), costs=costs(n))
        for m in multipliers
    ]
    return demand, results


def test_frontier_of_a_service_sweep_is_monotone() -> None:
    multipliers = [1.0, 2.0, 3.0, 4.0, 6.0, 8.0]
    _, results = sweep(multipliers)
    points = frontier(multipliers, results)
    # Higher order-up-to levels with the same demand and lead-time draws hold more stock and serve more.
    assert np.all(np.diff(points.average_on_hand) > 0.0)
    assert np.all(np.diff(points.fill_rate) >= 0.0)
    inventory, fill = points.efficient()
    assert np.all(np.diff(inventory) > 0.0)
    assert np.all(np.diff(fill) > 0.0)


def test_frontier_pools_the_selected_skus() -> None:
    multipliers = [1.0, 3.0]
    _, results = sweep(multipliers)
    index = np.array([0, 0, 4, 7])
    points = frontier(multipliers, results, sku_index=index)
    for k, r in enumerate(results):
        assert points.average_on_hand[k] == pytest.approx(r.average_on_hand[index].mean())
        assert points.fill_rate[k] == pytest.approx(r.served[index].sum() / r.demanded[index].sum())
    np.testing.assert_array_equal(points.parameter, multipliers)


@pytest.mark.parametrize("index", [np.array([], dtype=np.int64), np.array([0, 25]), np.array([-1])])
def test_frontier_rejects_invalid_sku_index(index: np.ndarray) -> None:
    _, results = sweep([1.0])
    with pytest.raises(ValueError, match="sku_index"):
        frontier([1.0], results, sku_index=index)


def test_frontier_rejects_mismatched_sweeps() -> None:
    _, results = sweep([1.0, 2.0])
    with pytest.raises(ValueError, match="equal length"):
        frontier([1.0], results)


def test_efficient_frontier_drops_dominated_and_undefined_points() -> None:
    points = Frontier(
        parameter=np.array([0.5, 0.7, 0.8, 0.9, 0.95]),
        average_on_hand=np.array([1.0, 3.0, 2.0, 4.0, 5.0]),
        fill_rate=np.array([0.5, 0.6, 0.7, 0.9, np.nan]),
    )
    inventory, fill = points.efficient()
    np.testing.assert_array_equal(inventory, [1.0, 2.0, 4.0])
    np.testing.assert_array_equal(fill, [0.5, 0.7, 0.9])


def test_matched_inventory_comparison_interpolates_and_never_extrapolates() -> None:
    policy = Frontier(
        parameter=np.array([0.5, 0.8, 0.95, 0.9]),
        average_on_hand=np.array([1.0, 2.0, 4.0, 3.0]),
        fill_rate=np.array([0.5, 0.7, 0.9, 0.6]),
    )
    rule = Frontier(
        parameter=np.array([2.0, 3.0, 4.0, 6.0, 8.0]),
        average_on_hand=np.array([0.5, 1.0, 3.0, 4.0, 5.0]),
        fill_rate=np.array([0.4, 0.45, 0.7, 0.85, 0.95]),
    )
    comparison = compare_at_matched_inventory(policy, rule)
    # Inventory 3 lies between the efficient points (2, 0.7) and (4, 0.9); the dominated (3, 0.6) is ignored.
    np.testing.assert_allclose(comparison.policy_fill_rate, [np.nan, 0.5, 0.8, 0.9, np.nan])
    np.testing.assert_allclose(comparison.difference, [np.nan, 0.05, 0.1, 0.05, np.nan])
    np.testing.assert_array_equal(comparison.reference_parameter, rule.parameter)


def test_matched_inventory_inside_the_reached_range_beyond_the_last_efficient_point() -> None:
    # The highest service level held the most stock (6) but filled slightly less than the one before it, so
    # it is dominated. Inventory 5 was still reached by the sweep: the frontier there is the best fill
    # achieved with no more stock, 0.95, not undefined. Inventory 7 was never reached and stays NaN.
    policy = Frontier(
        parameter=np.array([0.9, 0.95, 0.98]),
        average_on_hand=np.array([2.0, 4.0, 6.0]),
        fill_rate=np.array([0.8, 0.95, 0.949]),
    )
    rule = Frontier(
        parameter=np.array([3.0, 4.0, 6.0, 8.0]),
        average_on_hand=np.array([3.0, 5.0, 6.0, 7.0]),
        fill_rate=np.array([0.7, 0.9, 0.92, 0.96]),
    )
    comparison = compare_at_matched_inventory(policy, rule)
    np.testing.assert_allclose(comparison.policy_fill_rate, [0.875, 0.95, 0.95, np.nan])


def test_matched_inventory_comparison_of_simulated_sweeps() -> None:
    _, results = sweep([1.0, 2.0, 3.0, 5.0, 8.0])
    policy = frontier([1.0, 2.0, 3.0, 5.0, 8.0], results)
    comparison = compare_at_matched_inventory(policy, policy)
    np.testing.assert_allclose(comparison.difference, 0.0, atol=1e-12)
