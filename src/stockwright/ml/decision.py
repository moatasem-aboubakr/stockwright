"""Periodic-review (R, S) replenishment decisions from demand sample paths.

ARCHITECTURE §3.8, PREREGISTRATION §7.

Time convention (shared with ``simulate``): an order placed at the end of origin week ``t`` with lead time
``L`` weeks is available from week ``t + L + 1``; the next order (placed at ``t + R``) is available from week
``t + R + L + 1``. The inventory position after ordering therefore has to cover demand in weeks
``t + 1 .. t + R + L``, i.e. forecast horizons ``1 .. R + L`` (the protection interval).
"""

from __future__ import annotations

import heapq
import itertools
from collections.abc import Sequence
from dataclasses import dataclass
from functools import cached_property

import numpy as np
from numpy.typing import ArrayLike, NDArray
from scipy import stats

FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]
BoolArray = NDArray[np.bool_]


@dataclass(frozen=True)
class LeadTime:
    """Supplier lead time in whole weeks: a discretised gamma distribution truncated to ``1 .. max_weeks``.

    The gamma has the given mean and coefficient of variation (shape ``1/cv**2``, scale ``mean * cv**2``).
    Week ``w >= 2`` gets the gamma mass in ``[w - 0.5, w + 0.5)``; week 1 also absorbs the mass below 0.5
    because an order cannot arrive before the next weekly slot. Mass above ``max_weeks + 0.5`` is removed and
    the rest renormalised (truncation, as in PREREGISTRATION §2.3), so the mean of the discretised
    distribution (``mean``) can be below ``mean_weeks`` for long-tailed profiles. ``cv = 0`` is a
    deterministic lead time of ``round(mean_weeks)``.
    """

    mean_weeks: float
    cv: float
    max_weeks: int = 6

    def __post_init__(self) -> None:
        if not (np.isfinite(self.mean_weeks) and self.mean_weeks > 0.0):
            raise ValueError("mean_weeks must be a positive finite number")
        if not (np.isfinite(self.cv) and self.cv >= 0.0):
            raise ValueError("cv must be a non-negative finite number")
        if self.max_weeks < 1:
            raise ValueError("max_weeks must be at least 1")

    @property
    def support(self) -> IntArray:
        return np.arange(1, self.max_weeks + 1, dtype=np.int64)

    @cached_property
    def _pmf(self) -> FloatArray:
        if self.cv == 0.0:
            weeks = int(np.clip(np.floor(self.mean_weeks + 0.5), 1, self.max_weeks))
            point_mass = np.zeros(self.max_weeks)
            point_mass[weeks - 1] = 1.0
            return point_mass
        shape = 1.0 / self.cv**2
        scale = self.mean_weeks * self.cv**2
        edges = np.concatenate(([0.0], np.arange(1, self.max_weeks + 1) + 0.5))
        mass = np.diff(np.asarray(stats.gamma.cdf(edges, a=shape, scale=scale), dtype=np.float64))
        total = float(mass.sum())
        if total <= 0.0:
            raise ValueError(f"lead-time distribution has no mass within 1..{self.max_weeks} weeks")
        return mass / total

    def pmf(self) -> FloatArray:
        """Probabilities of lead times ``1 .. max_weeks`` (index ``w - 1`` holds ``P(L = w)``)."""
        return self._pmf.copy()

    @property
    def mean(self) -> float:
        return float(self.support @ self._pmf)

    def sample(self, size: int | tuple[int, ...], rng: np.random.Generator) -> IntArray:
        return rng.choice(self.support, size=size, p=self._pmf).astype(np.int64)


def sample_lead_times(
    lead_time: LeadTime | Sequence[LeadTime], n_skus: int, n_draws: int, rng: np.random.Generator
) -> IntArray:
    """Draw ``(n_skus, n_draws)`` integer lead times from one shared profile or one profile per SKU."""
    if isinstance(lead_time, LeadTime):
        return lead_time.sample((n_skus, n_draws), rng)
    if len(lead_time) != n_skus:
        raise ValueError(f"expected {n_skus} lead-time profiles, got {len(lead_time)}")
    draws = np.empty((n_skus, n_draws), dtype=np.int64)
    profiles = list(lead_time)
    for profile in dict.fromkeys(profiles):
        rows = np.array([i for i, p in enumerate(profiles) if p == profile], dtype=np.int64)
        draws[rows] = profile.sample((rows.size, n_draws), rng)
    return draws


@dataclass(frozen=True, eq=False)
class CostParameters:
    """Per-SKU unit economics used for expected and simulated costs.

    Holding cost per unit-week is ``holding_rate * unit_cost / weeks_per_year``; a lost sale costs the unit
    margin ``unit_price - unit_cost``. In the experiments these figures are simulated (PREREGISTRATION §2.3).
    """

    unit_cost: FloatArray
    unit_price: FloatArray
    holding_rate: float = 0.25
    weeks_per_year: float = 52.0

    def __post_init__(self) -> None:
        cost = np.asarray(self.unit_cost, dtype=np.float64)
        price = np.asarray(self.unit_price, dtype=np.float64)
        if cost.ndim != 1 or cost.shape != price.shape:
            raise ValueError("unit_cost and unit_price must be 1-D arrays of the same length")
        if not (np.all(np.isfinite(cost)) and np.all(cost > 0.0)):
            raise ValueError("unit_cost must be positive and finite")
        if not (np.all(np.isfinite(price)) and np.all(price >= cost)):
            raise ValueError("unit_price must be finite and at least unit_cost")
        if not (np.isfinite(self.holding_rate) and self.holding_rate >= 0.0):
            raise ValueError("holding_rate must be a non-negative finite number")
        if not (np.isfinite(self.weeks_per_year) and self.weeks_per_year > 0.0):
            raise ValueError("weeks_per_year must be positive")
        object.__setattr__(self, "unit_cost", cost)
        object.__setattr__(self, "unit_price", price)

    @property
    def n_skus(self) -> int:
        return int(self.unit_cost.size)

    @property
    def holding_cost_per_week(self) -> FloatArray:
        return self.holding_rate * self.unit_cost / self.weeks_per_year

    @property
    def unit_margin(self) -> FloatArray:
        return self.unit_price - self.unit_cost


@dataclass(frozen=True, eq=False)
class ProtectionDemand:
    """Monte Carlo demand over the lead time and over the protection interval, paired path by path.

    ``lead[i, p]`` is path ``p``'s demand in horizons ``1 .. L_ip`` and ``protection[i, p]`` its demand in
    ``1 .. R + L_ip``, with ``L_ip`` a lead-time draw. ``extrapolated[i]`` is True when some draw needed
    horizons beyond the forecast.
    """

    lead: FloatArray
    protection: FloatArray
    lead_times: IntArray
    review_period: int
    extrapolated: BoolArray

    @property
    def cycle_demand(self) -> FloatArray:
        """Expected demand in the review cycle served by this order, ``E[D_{R+L} - D_L]`` per SKU."""
        return np.mean(self.protection - self.lead, axis=1)


def protection_demand(
    paths: ArrayLike,
    lead_time: LeadTime | Sequence[LeadTime],
    review_period: int,
    rng: np.random.Generator,
) -> ProtectionDemand:
    """Sum each path of ``paths`` (shape ``(n, P, H)``) over a sampled protection interval.

    When ``review_period + L`` exceeds the forecast horizon ``H``, each missing week is filled with an
    independent draw from the same SKU's horizon-``H`` marginal (the horizon-``H`` value of a randomly
    permuted path). This repeats the last forecast marginal rather than extrapolating a trend, and ignores
    serial dependence beyond ``H``; the ``extrapolated`` flag marks SKUs where it was used.
    """
    demand_paths = np.asarray(paths, dtype=np.float64)
    if demand_paths.ndim != 3:
        raise ValueError("paths must have shape (n_skus, n_paths, horizon)")
    if not (np.all(np.isfinite(demand_paths)) and np.all(demand_paths >= 0.0)):
        raise ValueError("paths must be finite and non-negative")
    if review_period < 1:
        raise ValueError("review_period must be at least 1 week")
    n, n_paths, horizon = demand_paths.shape
    lead_times = sample_lead_times(lead_time, n, n_paths, rng)
    weeks_needed = review_period + int(lead_times.max())
    if weeks_needed > horizon:
        last = demand_paths[:, :, horizon - 1]
        extra = [last[:, rng.permutation(n_paths)] for _ in range(weeks_needed - horizon)]
        demand_paths = np.concatenate([demand_paths, np.stack(extra, axis=2)], axis=2)
    cumulative = np.cumsum(demand_paths, axis=2)
    lead = np.take_along_axis(cumulative, (lead_times - 1)[..., None], axis=2)[..., 0]
    protection = np.take_along_axis(cumulative, (lead_times - 1 + review_period)[..., None], axis=2)[..., 0]
    return ProtectionDemand(
        lead=lead,
        protection=protection,
        lead_times=lead_times,
        review_period=review_period,
        extrapolated=np.any(lead_times + review_period > horizon, axis=1),
    )


@dataclass(frozen=True, eq=False)
class OrderUpTo:
    """Order-up-to levels ``level`` (shape ``(n,)``) and the protection-interval demand behind them."""

    level: FloatArray
    demand: ProtectionDemand

    @property
    def extrapolated(self) -> BoolArray:
        return self.demand.extrapolated


def order_up_to(
    paths: ArrayLike,
    lead_time: LeadTime | Sequence[LeadTime],
    review_period: int,
    service_level: float | ArrayLike,
    rng: np.random.Generator,
) -> OrderUpTo:
    """Order-up-to level S = the ``service_level`` quantile of protection-interval demand, per SKU.

    The quantile is the inverse empirical CDF (smallest sample ``x`` with ``F_n(x) >= service_level``), so S
    is non-decreasing in the service level and equals the exact value when demand is deterministic.
    ``service_level`` is a scalar or one value per SKU, each in ``(0, 1)``.
    """
    demand = protection_demand(paths, lead_time, review_period, rng)
    n, n_paths = demand.protection.shape
    alpha = np.broadcast_to(np.asarray(service_level, dtype=np.float64), (n,))
    if not (np.all(alpha > 0.0) and np.all(alpha < 1.0)):
        raise ValueError("service_level must lie strictly inside (0, 1)")
    # Rounding before the ceiling stops 0.9 * 1000 = 900.0000000001 from selecting the 901st value.
    rank = np.ceil(np.round(alpha * n_paths, 9)).astype(np.int64)
    index = np.clip(rank - 1, 0, n_paths - 1)
    level = np.sort(demand.protection, axis=1)[np.arange(n), index]
    return OrderUpTo(level=level, demand=demand)


def merchant_order_up_to(history: ArrayLike, cover_weeks: float, lookback_weeks: int = 8) -> FloatArray:
    """The merchant's N-weeks rule: S = ``cover_weeks`` x mean demand of the last ``lookback_weeks`` weeks.

    ``history`` has shape ``(n, T)`` with NaN for weeks before a SKU existed; the mean uses the observed weeks
    within the window, and a SKU with none gets S = 0.
    """
    if not (np.isfinite(cover_weeks) and cover_weeks > 0.0):
        raise ValueError("cover_weeks must be positive")
    if lookback_weeks < 1:
        raise ValueError("lookback_weeks must be at least 1")
    y = np.asarray(history, dtype=np.float64)
    if y.ndim != 2 or y.shape[1] == 0:
        raise ValueError("history must have shape (n_skus, n_weeks) with at least one week")
    window = y[:, -lookback_weeks:]
    observed = ~np.isnan(window)
    if np.any(np.isinf(window)) or np.any(window[observed] < 0.0):
        raise ValueError("history must contain non-negative finite demand or NaN")
    count = observed.sum(axis=1)
    total = np.where(observed, window, 0.0).sum(axis=1)
    mean = np.divide(total, count, out=np.zeros_like(total), where=count > 0)
    level: FloatArray = cover_weeks * mean
    return level


@dataclass(frozen=True, eq=False)
class OrderPlan:
    """Proposed order per SKU with its expected review-cycle outcome.

    ``unconstrained_quantity`` is what the policy asks for after MOQ and case-pack rounding; ``quantity`` is
    what fits in the budget. Expectations use the backorder approximation of one review cycle (see
    ``propose_orders``).
    """

    quantity: IntArray
    unconstrained_quantity: IntArray
    order_cost: FloatArray
    expected_fill_rate: FloatArray
    expected_holding_cost: FloatArray
    expected_lost_sales_cost: FloatArray
    budget: float | None

    @property
    def total_cost(self) -> float:
        return float(self.order_cost.sum())

    @property
    def budget_binding(self) -> bool:
        return bool(np.any(self.quantity < self.unconstrained_quantity))


class _CycleCurve:
    """Expected review-cycle quantities of one SKU as functions of the post-order inventory position ``y``.

    With ``D_L`` and ``D_RL`` the lead-time and protection-interval demand, the units served in the cycle are
    ``E[min(D_RL, y)] - E[min(D_L, y)]`` (Silver, Pyke & Peterson's expected shortage per cycle
    ``E[(D_RL - y)+] - E[(D_L - y)+]`` subtracted from the expected cycle demand). Each ``E[min(D, y)]`` is
    evaluated from sorted samples and prefix sums in ``O(log P)`` per ``y``.
    """

    def __init__(self, lead: FloatArray, protection: FloatArray) -> None:
        self._lead = np.sort(lead)
        self._protection = np.sort(protection)
        self._lead_prefix = np.concatenate(([0.0], np.cumsum(self._lead)))
        self._protection_prefix = np.concatenate(([0.0], np.cumsum(self._protection)))

    @staticmethod
    def _expected_min(sorted_samples: FloatArray, prefix: FloatArray, y: FloatArray) -> FloatArray:
        below = np.searchsorted(sorted_samples, y, side="right")
        result: FloatArray = (prefix[below] + y * (sorted_samples.size - below)) / sorted_samples.size
        return result

    def served(self, y: FloatArray) -> FloatArray:
        return self._expected_min(self._protection, self._protection_prefix, y) - self._expected_min(
            self._lead, self._lead_prefix, y
        )


def _upper_hull(cost: FloatArray, gain: FloatArray) -> list[int]:
    """Indices of the upper concave hull of points sorted by increasing cost (Andrew's monotone chain).

    Only points strictly below the hull are dropped; collinear points are kept so that a linear stretch of the
    gain curve stays a sequence of single increments instead of one indivisible segment.
    """
    hull: list[int] = []
    for k in range(cost.size):
        while len(hull) >= 2:
            a, b = hull[-2], hull[-1]
            cross = (cost[b] - cost[a]) * (gain[k] - gain[a]) - (gain[b] - gain[a]) * (cost[k] - cost[a])
            if cross <= 0.0:
                break
            hull.pop()
        hull.append(k)
    return hull


def _allocate_budget(
    unconstrained: IntArray,
    *,
    first_order: IntArray,
    case_pack: IntArray,
    inventory_position: FloatArray,
    demand: ProtectionDemand,
    unit_cost: FloatArray,
    budget: float,
) -> IntArray:
    """Greedy allocation of ``budget`` by marginal expected units served per currency unit.

    Each SKU's feasible orders are 0 and ``first_order + m * case_pack`` up to its unconstrained quantity.
    The gain curve is not concave in general: an MOQ larger than one case is a lump, and the units served in
    the cycle, whose slope is ``P(D_L <= y < D_RL)``, stay flat while ``y`` is below the likely lead-time
    demand. The greedy therefore works on the upper concave hull of each SKU's (cost, gain) curve: hull
    segments have decreasing slopes and are bought in global slope order. When a segment does not fit the
    remaining budget, the largest affordable order inside it (the most gain, as the gain is non-decreasing)
    re-enters the queue at its own, lower slope, and the SKU closes once that partial order is bought or
    nothing inside the segment is affordable. Until the first misfit this is the exact solution of the
    problem's LP relaxation, so the shortfall from the integer optimum is at most one segment's gain; when
    every gain curve is concave and all increments cost the same, the greedy is exactly optimal.
    """
    quantity = np.zeros_like(unconstrained)
    # Per SKU: order levels, their cost and gain, and the hull indices that start a positive-slope segment.
    curves: dict[int, tuple[IntArray, FloatArray, FloatArray, list[int]]] = {}
    # Heap entries: (-slope, sku, hull segment k, index of the level bought if the entry is accepted).
    heap: list[tuple[float, int, int, int]] = []
    for i in np.flatnonzero(unconstrained > 0).tolist():
        levels = np.concatenate(
            ([0], np.arange(first_order[i], unconstrained[i] + 1, case_pack[i], dtype=np.int64))
        )
        curve = _CycleCurve(demand.lead[i], demand.protection[i])
        served = curve.served(inventory_position[i] + levels.astype(np.float64))
        gain = served - served[0]
        cost = levels * unit_cost[i]
        hull = _upper_hull(cost, gain)
        # Hull slopes decrease, so the positive-slope segments are a prefix of the hull.
        n_positive = sum(1 for a, b in itertools.pairwise(hull) if gain[b] > gain[a])
        if n_positive:
            curves[i] = (levels, cost, gain, hull[: n_positive + 1])
            heapq.heappush(heap, (-_slope(cost, gain, hull[0], hull[1]), i, 0, hull[1]))

    remaining = budget
    while heap:
        _, i, k, end = heapq.heappop(heap)
        levels, cost, gain, hull = curves[i]
        start = hull[k]
        cost_step = float(cost[end] - cost[start])
        if cost_step <= remaining:
            quantity[i] = levels[end]
            remaining -= cost_step
            if end == hull[k + 1] and k + 2 < len(hull):
                heapq.heappush(heap, (-_slope(cost, gain, hull[k + 1], hull[k + 2]), i, k + 1, hull[k + 2]))
            continue
        affordable = int(np.searchsorted(cost, cost[start] + remaining, side="right")) - 1
        partial = min(affordable, end - 1)
        if partial > start and gain[partial] > gain[start]:
            heapq.heappush(heap, (-_slope(cost, gain, start, partial), i, k, partial))
    return quantity


def _slope(cost: FloatArray, gain: FloatArray, start: int, end: int) -> float:
    return float((gain[end] - gain[start]) / (cost[end] - cost[start]))


def _integer_array(values: ArrayLike, n: int, name: str, minimum: int) -> IntArray:
    raw = np.broadcast_to(np.asarray(values, dtype=np.float64), (n,))
    if not (np.all(np.isfinite(raw)) and np.all(raw == np.round(raw)) and np.all(raw >= minimum)):
        raise ValueError(f"{name} must be whole numbers >= {minimum}")
    return raw.astype(np.int64)


def _ceil_to_multiple(values: IntArray, multiple: IntArray) -> IntArray:
    return multiple * (-(-values // multiple))


def propose_orders(
    order_up_to_level: ArrayLike,
    inventory_position: ArrayLike,
    demand: ProtectionDemand,
    *,
    costs: CostParameters,
    moq: ArrayLike = 0,
    case_pack: ArrayLike = 1,
    budget: float | None = None,
) -> OrderPlan:
    """Turn order-up-to levels into whole-unit orders respecting MOQ, case packs and an optional budget.

    The unconstrained order is ``S - IP`` rounded up to a whole unit, raised to the MOQ and rounded up to a
    multiple of the case pack (zero when ``IP >= S``). If the total cost exceeds ``budget`` the money is
    allocated greedily by marginal expected units served per currency unit (``_allocate_budget``); maximising
    units served maximises the portfolio fill rate, whose denominator (expected demand) does not depend on the
    orders.

    Expected outcomes are for the review cycle the order covers, with ``y = IP + q``: fill rate
    ``served(y) / E[D_RL - D_L]`` (1 when no demand is expected), holding cost
    ``h * R * (E[(y - D_L)+] + E[(y - D_RL)+]) / 2`` (average of on-hand at the start and end of the cycle),
    and lost-sales cost ``margin * (E[D_RL - D_L] - served(y))``. These are backorder-style approximations
    used to rank and explain orders; ``simulate.replay`` measures lost-sales outcomes.
    """
    target = np.asarray(order_up_to_level, dtype=np.float64)
    position = np.asarray(inventory_position, dtype=np.float64)
    n = demand.protection.shape[0]
    if target.shape != (n,) or position.shape != (n,):
        raise ValueError(f"order_up_to_level and inventory_position must have shape ({n},)")
    if not (np.all(np.isfinite(target)) and np.all(np.isfinite(position))):
        raise ValueError("order_up_to_level and inventory_position must be finite")
    if costs.n_skus != n:
        raise ValueError(f"costs describe {costs.n_skus} SKUs, expected {n}")
    if budget is not None and not (np.isfinite(budget) and budget >= 0.0):
        raise ValueError("budget must be a non-negative finite number or None")
    min_order = _integer_array(moq, n, "moq", 0)
    pack = _integer_array(case_pack, n, "case_pack", 1)

    shortfall = np.ceil(target - position)
    needed = shortfall > 0.0
    units = np.where(needed, shortfall, 0.0).astype(np.int64)
    unconstrained = np.where(needed, _ceil_to_multiple(np.maximum(units, min_order), pack), 0)

    quantity = unconstrained
    if budget is not None and float(unconstrained @ costs.unit_cost) > budget:
        first_order = _ceil_to_multiple(np.maximum(min_order, 1), pack)
        quantity = _allocate_budget(
            unconstrained,
            first_order=first_order,
            case_pack=pack,
            inventory_position=position,
            demand=demand,
            unit_cost=costs.unit_cost,
            budget=budget,
        )

    y = (position + quantity)[:, None]
    expected_min_lead = np.mean(np.minimum(demand.lead, y), axis=1)
    expected_min_protection = np.mean(np.minimum(demand.protection, y), axis=1)
    served = expected_min_protection - expected_min_lead
    cycle = demand.cycle_demand
    fill_rate = np.divide(served, cycle, out=np.ones_like(cycle), where=cycle > 0.0)
    on_hand_start = y[:, 0] - expected_min_lead
    on_hand_end = y[:, 0] - expected_min_protection
    holding = costs.holding_cost_per_week * demand.review_period * (on_hand_start + on_hand_end) / 2.0
    lost = costs.unit_margin * np.maximum(cycle - served, 0.0)
    return OrderPlan(
        quantity=quantity,
        unconstrained_quantity=unconstrained,
        order_cost=quantity * costs.unit_cost,
        expected_fill_rate=fill_rate,
        expected_holding_cost=holding,
        expected_lost_sales_cost=lost,
        budget=budget,
    )
