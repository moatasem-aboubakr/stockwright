"""Probabilistic and point forecast metrics (ARCHITECTURE §3.7; PREREGISTRATION §5).

Conventions follow fev-bench (Shchur et al., 2025, "fev-bench: A Realistic Benchmark for Time Series
Forecasting"): the quantile loss at level τ is ``2 rho_tau(y - q)`` with the pinball loss
``rho_tau(u) = max(τ u, (τ - 1) u)``, so that averaging it over a dense grid of levels approximates the
CRPS. The scaled quantile loss divides by the SKU's in-sample mean absolute one-step naive error (MASE-style
scale).

Per-observation functions return arrays aligned with ``y`` so that callers can aggregate over any grouping;
WQL and WAPE are ratios of sums and return one number for the rows passed in.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

import numpy as np
import pandas as pd

from stockwright.ml.constants import INTERVALS, LEVELS, SQL_LEVELS, level_col, quantile_matrix

BREAKDOWNS: Final[tuple[str, ...]] = ("h", "cls", "tenant")
GROUP_KEYS: Final[tuple[str, ...]] = ("model", "variant")


def _levels(levels: Sequence[float]) -> np.ndarray:
    tau = np.asarray(levels, dtype=np.float64)
    if tau.ndim != 1 or tau.size == 0 or np.any(tau <= 0) or np.any(tau >= 1) or np.any(np.diff(tau) <= 0):
        raise ValueError("levels must be strictly increasing values in (0, 1)")
    return tau


def _check(y: np.ndarray, Q: np.ndarray, tau: np.ndarray) -> tuple[np.ndarray, np.ndarray]:
    y = np.asarray(y, dtype=np.float64)
    Q = np.asarray(Q, dtype=np.float64)
    if y.ndim != 1 or Q.shape != (y.size, tau.size):
        raise ValueError(
            f"expected y of shape (n,) and Q of shape (n, {tau.size}); got {y.shape} and {Q.shape}"
        )
    return y, Q


def pinball(y: np.ndarray, Q: np.ndarray, levels: Sequence[float]) -> np.ndarray:
    """Pinball loss rho_tau(y - q) per observation and level, shape (n, L)."""
    tau = _levels(levels)
    y, Q = _check(y, Q, tau)
    error = y[:, None] - Q
    return np.asarray(np.maximum(tau * error, (tau - 1.0) * error), dtype=np.float64)


def scaled_quantile_loss(
    y: np.ndarray, Q: np.ndarray, levels: Sequence[float], scale: np.ndarray
) -> np.ndarray:
    """fev-bench SQL per observation: mean over levels of 2 rho_tau(y - q_τ), divided by the SKU scale."""
    return 2.0 * pinball(y, Q, levels).mean(axis=1) / np.asarray(scale, dtype=np.float64)


def wql(y: np.ndarray, Q: np.ndarray, levels: Sequence[float]) -> float:
    """Weighted quantile loss: Σ_i mean_τ 2 rho_tau / Σ_i |y_i|; NaN when every actual is zero."""
    loss = 2.0 * pinball(y, Q, levels).mean(axis=1).sum()
    total = float(np.abs(np.asarray(y, dtype=np.float64)).sum())
    return float(loss / total) if total > 0 else float("nan")


def crps_from_quantiles(y: np.ndarray, Q: np.ndarray, levels: Sequence[float]) -> np.ndarray:
    """CRPS ≈ ∫ 2 rho_tau(y - q_τ) dτ by the trapezoid rule over the given levels, per observation.

    The integral covers [τ_1, τ_L] only (the tails beyond the outer levels are not extrapolated), so with a
    coarse grid this slightly underestimates the CRPS (Laio & Tamea, 2007, HESS 11:1267-1277).
    """
    tau = _levels(levels)
    if tau.size < 2:
        raise ValueError("the trapezoid rule needs at least two levels")
    loss = 2.0 * pinball(y, Q, levels)
    return np.asarray(np.trapezoid(loss, tau, axis=1), dtype=np.float64)


def coverage(y: np.ndarray, lo: np.ndarray, hi: np.ndarray) -> np.ndarray:
    """1.0 where lo <= y <= hi, else 0.0."""
    y = np.asarray(y, dtype=np.float64)
    return ((np.asarray(lo) <= y) & (y <= np.asarray(hi))).astype(np.float64)


def interval_score(y: np.ndarray, lo: np.ndarray, hi: np.ndarray, alpha: float) -> np.ndarray:
    """Winkler / interval score of the central (1 - alpha) interval (Gneiting & Raftery, 2007, eq. 43)."""
    if not 0 < alpha < 1:
        raise ValueError("alpha must be in (0, 1)")
    y = np.asarray(y, dtype=np.float64)
    lo = np.asarray(lo, dtype=np.float64)
    hi = np.asarray(hi, dtype=np.float64)
    if np.any(lo > hi):
        raise ValueError("interval lower bounds must not exceed upper bounds")
    below = np.maximum(lo - y, 0.0)
    above = np.maximum(y - hi, 0.0)
    return np.asarray((hi - lo) + (2.0 / alpha) * (below + above), dtype=np.float64)


def mase(y: np.ndarray, point: np.ndarray, scale: np.ndarray) -> np.ndarray:
    """Absolute error of the point forecast divided by the SKU scale, per observation."""
    y = np.asarray(y, dtype=np.float64)
    return np.abs(y - np.asarray(point, dtype=np.float64)) / np.asarray(scale, dtype=np.float64)


def wape(y: np.ndarray, point: np.ndarray) -> float:
    """Σ|y - point| / Σ|y|; NaN when every actual is zero."""
    y = np.asarray(y, dtype=np.float64)
    total = float(np.abs(y).sum())
    if total == 0:
        return float("nan")
    return float(np.abs(y - np.asarray(point, dtype=np.float64)).sum() / total)


def pit_values(y: np.ndarray, Q: np.ndarray, levels: Sequence[float], rng: np.random.Generator) -> np.ndarray:
    """Randomised probability integral transform from quantile forecasts.

    When y falls strictly between two distinct quantiles the PIT is the linear interpolation through
    (q_k, τ_k). Otherwise it is drawn uniformly from the set of levels whose quantile is y (Czado, Gneiting &
    Held, 2009, Biometrics 65:1254-1261), with the quantile function read as the step function
    Q(u) = q_k on (τ_{k-1}, τ_k]: with j quantiles strictly below y and m at or below it, a tie (m > j,
    typical for count data, e.g. zero demand) draws from (τ_j, τ_m), y below the lowest quantile from
    (0, τ_1) and y above the highest from (τ_L, 1). Adjacent integer values then tile [0, 1] without gaps, so
    a calibrated forecaster yields uniform PIT values on count data as well as on continuous data.
    """
    tau = _levels(levels)
    y, Q = _check(y, Q, tau)
    if np.any(np.diff(Q, axis=1) < 0):
        raise ValueError("quantiles must be non-decreasing across levels")
    n_levels = tau.size
    below = (y[:, None] > Q).sum(axis=1)
    at_or_below = (y[:, None] >= Q).sum(axis=1)
    padded = np.r_[0.0, tau, 1.0]
    # The draw spans (τ_j, τ_m) with τ_0 = 0; below q_1 it is (0, τ_1) and above q_L it is (τ_L, 1). Starting
    # a tie at τ_j rather than at τ_{j+1} is what makes consecutive integer values share their boundaries.
    lower = padded[below]
    upper = padded[at_or_below]
    upper[at_or_below == 0] = tau[0]
    upper[below == n_levels] = 1.0
    inside = (below == at_or_below) & (below >= 1) & (below < n_levels)
    pit = lower + rng.uniform(size=y.size) * (upper - lower)
    if inside.any():
        k = below[inside] - 1
        rows = np.flatnonzero(inside)
        q_lo, q_hi = Q[rows, k], Q[rows, k + 1]
        pit[inside] = tau[k] + (tau[k + 1] - tau[k]) * (y[inside] - q_lo) / (q_hi - q_lo)
    return np.asarray(pit, dtype=np.float64)


def metric_scale(demand: pd.DataFrame, cutoff: pd.Timestamp) -> pd.Series:
    """Per-SKU mean absolute one-step naive error over weeks <= cutoff (fev-bench scale with season 1).

    NaN for SKUs with fewer than two weeks or a zero scale: scaled metrics are undefined for them.
    """
    window = demand.loc[demand["week"] <= cutoff, ["sku", "week", "y"]].sort_values(["sku", "week"])
    step = window.groupby("sku", sort=True)["y"].diff().abs()
    scale = step.groupby(window["sku"]).mean()
    scale = scale.where(scale > 0)
    scale.index = scale.index.astype(str)
    return scale.rename("scale").rename_axis("sku")


def _row_metrics(scored: pd.DataFrame, levels: Sequence[float]) -> pd.DataFrame:
    missing_levels = [q for q in (*SQL_LEVELS, 0.5) if q not in levels]
    if missing_levels:
        raise ValueError(f"summarise needs levels {missing_levels}")
    y = scored["y"].to_numpy(dtype=np.float64)
    scale = scored["scale"].to_numpy(dtype=np.float64)
    full = quantile_matrix(scored, levels)
    sql_q = quantile_matrix(scored, SQL_LEVELS)
    median = scored[level_col(0.5)].to_numpy(dtype=np.float64)
    with np.errstate(divide="ignore", invalid="ignore"):
        rows: dict[str, np.ndarray] = {
            "sql": scaled_quantile_loss(y, sql_q, SQL_LEVELS, scale),
            "wql_num": 2.0 * pinball(y, sql_q, SQL_LEVELS).mean(axis=1),
            "abs_y": np.abs(y),
            "scaled_crps": crps_from_quantiles(y, full, levels) / scale,
            "mase": mase(y, median, scale),
            "wape_num": np.abs(y - median),
        }
        for width, (lo_level, hi_level) in INTERVALS.items():
            if lo_level in levels and hi_level in levels:
                lo = scored[level_col(lo_level)].to_numpy(dtype=np.float64)
                hi = scored[level_col(hi_level)].to_numpy(dtype=np.float64)
                rows[f"coverage_{width}"] = coverage(y, lo, hi)
                rows[f"scaled_interval_score_{width}"] = interval_score(y, lo, hi, 1.0 - width / 100) / scale
    frame = pd.DataFrame(rows, index=scored.index)
    return frame.replace([np.inf, -np.inf], np.nan)


def summarise(scored: pd.DataFrame, levels: Sequence[float] = LEVELS) -> pd.DataFrame:
    """Tidy metric table of a Scored frame: overall and per horizon, class and tenant (when present).

    Columns: the grouping keys present among ``model`` and ``variant``; ``by`` (``overall``, ``h``, ``cls`` or
    ``tenant``); ``group`` (the breakdown value as text, ``all`` for overall); ``metric``; ``value``; ``n``
    (observations that entered the value). Scaled metrics (``sql``, ``scaled_crps``, ``mase``,
    ``scaled_interval_score_*``) average the rows with a finite scale; ``wql`` and ``wape`` are ratios of
    sums.
    """
    keys = [k for k in GROUP_KEYS if k in scored.columns]
    metrics = _row_metrics(scored, levels)
    data = pd.concat([scored[[*keys, *(b for b in BREAKDOWNS if b in scored.columns)]], metrics], axis=1)
    data["overall"] = "all"
    mean_metrics = [c for c in metrics.columns if c not in ("wql_num", "abs_y", "wape_num")]

    tables: list[pd.DataFrame] = []
    for by in ("overall", *(b for b in BREAKDOWNS if b in scored.columns)):
        grouped = data.groupby([*keys, by], sort=True, dropna=False)
        means = grouped[mean_metrics].mean()
        counts = grouped[mean_metrics].count()
        sums = grouped[["wql_num", "abs_y", "wape_num"]].sum()
        size = grouped.size()
        ratios = pd.DataFrame(
            {
                "wql": (sums["wql_num"] / sums["abs_y"]).where(sums["abs_y"] > 0),
                "wape": (sums["wape_num"] / sums["abs_y"]).where(sums["abs_y"] > 0),
            }
        )
        values = pd.concat([means, ratios], axis=1)
        n = pd.concat([counts, pd.DataFrame({"wql": size, "wape": size})], axis=1)
        ids = [*keys, by]
        long = values.reset_index().melt(id_vars=ids, var_name="metric", value_name="value")
        counted = n.reset_index().melt(id_vars=ids, var_name="metric", value_name="n")
        long = long.merge(counted, on=[*ids, "metric"], validate="one_to_one").rename(columns={by: "group"})
        long.insert(len(keys), "by", by)
        long["group"] = long["group"].astype(str)
        tables.append(long)
    result = pd.concat(tables, ignore_index=True)
    result["n"] = result["n"].astype(np.int64)
    return result.loc[:, [*keys, "by", "group", "metric", "value", "n"]]
