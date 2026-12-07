"""Lost-sales periodic-review inventory replay and matched-inventory comparison.

ARCHITECTURE §3.8, PREREGISTRATION §7.

Each simulated week ``t`` runs in this order for all SKUs at once:

1. receive every outstanding order due at the start of week ``t``;
2. serve ``min(on_hand, demand)``; unmet demand is lost (no backorders);
3. review: order ``ceil(S_t - (on_hand + on_order))`` units if positive, with a freshly sampled lead
   time ``L``; the order is received at the start of week ``t + L + 1`` (the convention of ``decision``:
   lead time ``L`` means ``L`` full weeks in transit). Several orders can be outstanding and they may cross.
"""

from __future__ import annotations

from collections.abc import Callable, Sequence
from dataclasses import dataclass

import numpy as np
from numpy.typing import ArrayLike, NDArray

from stockwright.ml.decision import CostParameters, LeadTime, sample_lead_times

FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]


@dataclass(frozen=True, eq=False)
class PolicyState:
    """What an order-up-to policy may see at the review of week ``week`` (after that week's demand).

    ``demand_observed`` is a read-only ``(n, week + 1)`` view of the realised demand up to this week.
    """

    week: int
    on_hand: FloatArray
    on_order: FloatArray
    demand_observed: FloatArray

    @property
    def inventory_position(self) -> FloatArray:
        return self.on_hand + self.on_order


Policy = Callable[[PolicyState], ArrayLike]
"""Returns the order-up-to level of every SKU, shape ``(n,)``, for the review described by the state."""


@dataclass(frozen=True, eq=False)
class ReplayResult:
    """Per-SKU outcome of a replay over ``W`` weeks, with the weekly traces it was computed from.

    ``fill_rate`` is units served / units demanded (NaN for a SKU with no demand). ``cycle_service_level`` is
    the share of weeks without lost sales and ``stockout_weeks`` the number of weeks with some.
    ``average_on_hand`` and the holding cost use end-of-week on-hand; the lost-margin cost is lost units times
    the unit margin. ``on_hand`` (end of week), ``orders`` (placed at each review) and ``received`` (at the
    start of each week) are the ``(n, W)`` weekly traces; ``on_order_end`` is still in transit at the end.
    """

    demanded: FloatArray
    served: FloatArray
    lost: FloatArray
    fill_rate: FloatArray
    cycle_service_level: FloatArray
    stockout_weeks: IntArray
    average_on_hand: FloatArray
    holding_cost: FloatArray
    lost_margin_cost: FloatArray
    initial_on_hand: FloatArray
    on_hand: FloatArray
    orders: FloatArray
    received: FloatArray
    on_order_end: FloatArray

    @property
    def units_ordered(self) -> FloatArray:
        return np.sum(self.orders, axis=1)


def _validated_demand(demand_actual: ArrayLike) -> FloatArray:
    demand = np.array(demand_actual, dtype=np.float64)
    if demand.ndim != 2 or demand.shape[1] == 0:
        raise ValueError("demand_actual must have shape (n_skus, n_weeks) with at least one week")
    if not (np.all(np.isfinite(demand)) and np.all(demand >= 0.0)):
        raise ValueError("demand_actual must be finite and non-negative")
    return demand


def _validated_levels(levels: ArrayLike, shape: tuple[int, ...], what: str) -> FloatArray:
    values = np.asarray(levels, dtype=np.float64)
    if values.shape != shape:
        raise ValueError(f"{what} must have shape {shape}, got {values.shape}")
    if not np.all(np.isfinite(values)):
        raise ValueError(f"{what} must be finite")
    return values


def replay(
    policy: Policy | ArrayLike,
    demand_actual: ArrayLike,
    lead_time: LeadTime | Sequence[LeadTime],
    rng: np.random.Generator,
    *,
    costs: CostParameters,
    initial_on_hand: ArrayLike | None = None,
) -> ReplayResult:
    """Replay a lost-sales (R = 1, S_t) policy against realised demand of shape ``(n, W)``.

    ``policy`` is either a precomputed ``(n, W)`` array of order-up-to levels or a callback receiving a
    ``PolicyState``. ``initial_on_hand`` defaults to the policy's own first level rounded up to whole units
    (PREREGISTRATION §7); it is required with a callback. All lead times are drawn up front, so two replays
    with equally seeded generators face the same supply (common random numbers across a parameter sweep).
    """
    demand = _validated_demand(demand_actual)
    n, n_weeks = demand.shape
    if costs.n_skus != n:
        raise ValueError(f"costs describe {costs.n_skus} SKUs, expected {n}")

    if callable(policy):
        level_at: Policy = policy
        if initial_on_hand is None:
            raise ValueError("initial_on_hand is required when the policy is a callback")
        start = _validated_levels(initial_on_hand, (n,), "initial_on_hand")
    else:
        precomputed = _validated_levels(policy, (n, n_weeks), "order-up-to levels")

        def level_at(state: PolicyState) -> FloatArray:
            return precomputed[:, state.week]

        start = (
            np.ceil(np.maximum(precomputed[:, 0], 0.0))
            if initial_on_hand is None
            else _validated_levels(initial_on_hand, (n,), "initial_on_hand")
        )
    if np.any(start < 0.0):
        raise ValueError("initial_on_hand must be non-negative")
    # The policy sees read-only views of the realised demand; nothing it does can alter the replay's input.
    demand.setflags(write=False)

    lead_times = sample_lead_times(lead_time, n, n_weeks, rng)
    rows = np.arange(n)
    due = np.zeros((n, n_weeks + int(lead_times.max()) + 1))
    on_hand = start.copy()
    on_order = np.zeros(n)
    on_hand_trace = np.empty((n, n_weeks))
    orders = np.empty((n, n_weeks))
    received = np.empty((n, n_weeks))
    served = np.empty((n, n_weeks))

    for t in range(n_weeks):
        received[:, t] = due[:, t]
        on_hand += due[:, t]
        on_order -= due[:, t]
        served[:, t] = np.minimum(on_hand, demand[:, t])
        on_hand -= served[:, t]
        state = PolicyState(
            week=t, on_hand=on_hand.copy(), on_order=on_order.copy(), demand_observed=demand[:, : t + 1]
        )
        level = _validated_levels(level_at(state), (n,), "order-up-to levels")
        quantity = np.maximum(np.ceil(level - (on_hand + on_order)), 0.0)
        due[rows, t + lead_times[:, t] + 1] += quantity
        on_order += quantity
        orders[:, t] = quantity
        on_hand_trace[:, t] = on_hand

    demanded = demand.sum(axis=1)
    served_total = served.sum(axis=1)
    lost_weekly = demand - served
    lost = lost_weekly.sum(axis=1)
    stockout = lost_weekly > 0.0
    average_on_hand = on_hand_trace.mean(axis=1)
    return ReplayResult(
        demanded=demanded,
        served=served_total,
        lost=lost,
        fill_rate=np.divide(served_total, demanded, out=np.full(n, np.nan), where=demanded > 0.0),
        cycle_service_level=1.0 - stockout.mean(axis=1),
        stockout_weeks=stockout.sum(axis=1).astype(np.int64),
        average_on_hand=average_on_hand,
        holding_cost=costs.holding_cost_per_week * on_hand_trace.sum(axis=1),
        lost_margin_cost=costs.unit_margin * lost,
        initial_on_hand=start,
        on_hand=on_hand_trace,
        orders=orders,
        received=received,
        on_order_end=on_order,
    )


@dataclass(frozen=True, eq=False)
class Frontier:
    """Portfolio (average on-hand units per SKU-week, fill rate) per value of a swept policy parameter."""

    parameter: FloatArray
    average_on_hand: FloatArray
    fill_rate: FloatArray

    def efficient(self) -> tuple[FloatArray, FloatArray]:
        """Non-dominated points sorted by inventory.

        Each kept point has a strictly higher fill rate than every point holding less or equal inventory. A
        dominated point is never the best achievable fill at its inventory, so it is not on the frontier; the
        kept points are strictly increasing in both coordinates.
        """
        keep = np.isfinite(self.average_on_hand) & np.isfinite(self.fill_rate)
        inventory, fill = self.average_on_hand[keep], self.fill_rate[keep]
        order = np.lexsort((-fill, inventory))
        inventory, fill = inventory[order], fill[order]
        best_before = np.concatenate(([-np.inf], np.maximum.accumulate(fill)[:-1]))
        efficient = fill > best_before
        return inventory[efficient], fill[efficient]


def frontier(
    parameters: Sequence[float],
    results: Sequence[ReplayResult],
    *,
    sku_index: ArrayLike | None = None,
) -> Frontier:
    """Aggregate a parameter sweep (one replay per parameter value) into a portfolio frontier.

    ``sku_index`` selects SKUs, with repetition allowed, so a bootstrap over SKUs can recompute the
    frontier on a resample without re-running the replays. Fill rate is pooled (total served / total
    demanded, NaN when nothing was demanded); inventory is the mean over the selected SKUs of their
    average on-hand.
    """
    if len(parameters) != len(results) or not results:
        raise ValueError("parameters and results must be non-empty and of equal length")
    n = results[0].demanded.size
    if any(r.demanded.size != n for r in results):
        raise ValueError("every replay in a sweep must cover the same SKUs")
    index = np.arange(n) if sku_index is None else np.asarray(sku_index, dtype=np.int64)
    if index.ndim != 1 or index.size == 0 or np.any(index < 0) or np.any(index >= n):
        raise ValueError("sku_index must be a non-empty 1-D array of valid SKU positions")
    inventory = np.array([r.average_on_hand[index].mean() for r in results])
    demanded = np.array([r.demanded[index].sum() for r in results])
    served = np.array([r.served[index].sum() for r in results])
    fill = np.divide(served, demanded, out=np.full(len(results), np.nan), where=demanded > 0.0)
    return Frontier(
        parameter=np.asarray(parameters, dtype=np.float64), average_on_hand=inventory, fill_rate=fill
    )


@dataclass(frozen=True, eq=False)
class MatchedComparison:
    """Policy fill rate interpolated at each reference point's inventory, and policy - reference."""

    reference_parameter: FloatArray
    average_on_hand: FloatArray
    reference_fill_rate: FloatArray
    policy_fill_rate: FloatArray

    @property
    def difference(self) -> FloatArray:
        return self.policy_fill_rate - self.reference_fill_rate


def compare_at_matched_inventory(policy: Frontier, reference: Frontier) -> MatchedComparison:
    """Compare fill rates at equal average inventory (PREREGISTRATION §7).

    The policy's efficient frontier is interpolated linearly between its points, which are strictly
    increasing in both coordinates, so the interpolant is monotone. Beyond the last efficient point and up
    to the largest inventory any swept point held, the frontier stays at the last efficient fill rate: the
    points there are dominated (no more fill for more stock), and that fill rate is already achieved with
    less inventory. Reference inventories outside the policy's reached range ``[min, max]`` get NaN: the
    comparison is never extrapolated beyond the inventories the sweep reached.
    """
    inventory, fill = policy.efficient()
    target = reference.average_on_hand
    matched = np.full(target.shape, np.nan)
    if inventory.size:
        valid = np.isfinite(policy.average_on_hand) & np.isfinite(policy.fill_rate)
        reached = float(policy.average_on_hand[valid].max())
        inside = np.isfinite(target) & (target >= inventory[0]) & (target <= reached)
        # np.interp holds the last fill rate to the right of the last efficient point.
        matched[inside] = np.interp(target[inside], inventory, fill)
    return MatchedComparison(
        reference_parameter=reference.parameter,
        average_on_hand=target,
        reference_fill_rate=reference.fill_rate,
        policy_fill_rate=matched,
    )
