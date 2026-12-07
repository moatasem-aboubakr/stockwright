"""Joint demand sample paths from calibrated quantile forecasts (ARCHITECTURE §3.8, PREREGISTRATION §7).

A forecast gives, per SKU and horizon, quantiles at a fixed grid of levels. Replenishment decisions need the
joint distribution of demand over several weeks, so the per-horizon marginals are tied together with a
Gaussian AR(1) copula: the latent process is ``z_1 ~ N(0, 1)``,
``z_h = rho * z_{h-1} + sqrt(1 - rho**2) * eps_h``, which is stationary with standard-normal marginals and
``corr(z_h, z_{h+k}) = rho**k``. Each latent value is pushed through the forecast's quantile function at
``u = Phi(z_h)``, so every horizon keeps exactly its forecast marginal.
"""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

import numpy as np
from numpy.typing import ArrayLike, NDArray
from scipy import special

FloatArray = NDArray[np.float64]

# Probabilities are clipped to [_U_EPS, 1 - _U_EPS] before evaluating the exponential tails so that a latent
# draw whose normal CDF rounds to exactly 0 or 1 cannot produce an infinite quantile. The clip only affects
# draws with probability below 1e-12.
_U_EPS: Final[float] = 1e-12


def _validated_levels(levels: Sequence[float]) -> FloatArray:
    lv = np.asarray(levels, dtype=np.float64)
    if lv.ndim != 1 or lv.size < 2:
        raise ValueError("levels must be a 1-D sequence of at least two probabilities")
    if not (np.all(lv > 0.0) and np.all(lv < 1.0)):
        raise ValueError("levels must lie strictly inside (0, 1)")
    if not np.all(np.diff(lv) > 0.0):
        raise ValueError("levels must be strictly increasing")
    return lv


def _validated_quantiles(Q: ArrayLike, n_levels: int) -> FloatArray:
    q = np.asarray(Q, dtype=np.float64)
    if q.ndim < 1 or q.shape[-1] != n_levels:
        raise ValueError(f"quantile array must have a last axis of length {n_levels} (one per level)")
    if not np.all(np.isfinite(q)):
        raise ValueError("quantiles must be finite")
    if not np.all(np.diff(q, axis=-1) >= 0.0):
        raise ValueError("quantiles must be non-decreasing across levels")
    return q


def quantile_function(Q: ArrayLike, levels: Sequence[float], u: ArrayLike) -> FloatArray:
    """Evaluate each forecast's quantile function at probabilities ``u``.

    ``Q`` has shape ``(..., L)`` (quantiles at ``levels``, non-decreasing along the last axis) and ``u`` must
    broadcast against ``Q.shape[:-1]``; the result has the broadcast shape.

    Between the outer levels the quantile function is linear in the probability. Beyond them it continues as
    an exponential tail fitted to the outermost spacing: an exponential distribution with mean ``beta`` has
    ``q(t2) - q(t1) = beta * ln((1 - t1) / (1 - t2))``, so the upper tail is
    ``q_L + beta_hi * ln((1 - t_L) / (1 - u))`` with ``beta_hi`` solved from the last two levels, and the
    lower tail mirrors it as ``q_1 - beta_lo * ln(t_1 / u)``. Results are floored at zero (demand is
    non-negative).
    """
    lv = _validated_levels(levels)
    q = _validated_quantiles(Q, lv.size)
    p = np.clip(np.asarray(u, dtype=np.float64), _U_EPS, 1.0 - _U_EPS)
    shape = np.broadcast_shapes(q.shape[:-1], p.shape)
    p = np.broadcast_to(p, shape)
    q_view = np.broadcast_to(q, (*shape, lv.size))

    j = np.clip(np.searchsorted(lv, p, side="right") - 1, 0, lv.size - 2)
    q_lo = np.take_along_axis(q_view, j[..., None], axis=-1)[..., 0]
    q_hi = np.take_along_axis(q_view, (j + 1)[..., None], axis=-1)[..., 0]
    weight = np.clip((p - lv[j]) / (lv[j + 1] - lv[j]), 0.0, 1.0)
    x = q_lo + weight * (q_hi - q_lo)

    beta_lo = (q[..., 1] - q[..., 0]) / np.log(lv[1] / lv[0])
    beta_hi = (q[..., -1] - q[..., -2]) / np.log((1.0 - lv[-2]) / (1.0 - lv[-1]))
    lower_tail = q[..., 0] - beta_lo * np.log(lv[0] / p)
    upper_tail = q[..., -1] + beta_hi * np.log((1.0 - lv[-1]) / (1.0 - p))
    x = np.where(p < lv[0], lower_tail, x)
    x = np.where(p > lv[-1], upper_tail, x)
    return np.maximum(x, 0.0)


def sample_paths(
    Q: ArrayLike,
    levels: Sequence[float],
    rho: ArrayLike,
    n_paths: int,
    rng: np.random.Generator,
) -> FloatArray:
    """Draw joint demand paths ``(n, n_paths, H)`` from quantile forecasts ``Q`` of shape ``(n, H, L)``.

    ``rho`` (shape ``(n,)``, each in ``[-1, 1]``) is the lag-1 correlation of the latent Gaussian AR(1)
    process per SKU; ``rho = 0`` gives independent horizons and ``rho = 1`` comonotone ones. Memory is
    ``n * n_paths * H`` float64 values; callers with large catalogues should process SKUs in chunks.
    """
    lv = _validated_levels(levels)
    q = _validated_quantiles(Q, lv.size)
    if q.ndim != 3:
        raise ValueError("Q must have shape (n_skus, horizon, n_levels)")
    n, horizon, _ = q.shape
    r = np.asarray(rho, dtype=np.float64)
    if r.shape != (n,):
        raise ValueError(f"rho must have shape ({n},)")
    if not (np.all(np.isfinite(r)) and np.all(np.abs(r) <= 1.0)):
        raise ValueError("rho must be finite and within [-1, 1]")
    if n_paths < 1:
        raise ValueError("n_paths must be at least 1")

    # The innovations are turned into the AR(1) latent process in place, one horizon at a time.
    z = rng.standard_normal((n, n_paths, horizon))
    r_col = r[:, None]
    innovation_scale = np.sqrt(1.0 - r_col**2)
    for h in range(1, horizon):
        z[..., h] = r_col * z[..., h - 1] + innovation_scale * z[..., h]
    u = np.asarray(special.ndtr(z), dtype=np.float64)
    return quantile_function(q[:, None, :, :], levels, u)


def lag1_autocorrelation(history: ArrayLike, *, shrinkage: float = 10.0) -> FloatArray:
    """Shrunk lag-1 autocorrelation of each demand series in ``history`` ``(n, T)``, returned as ``(n,)``.

    NaN marks weeks without data (for example before a SKU's first sale); pairs with a missing member
    contribute nothing. The estimator is the standard sample autocorrelation (Box & Jenkins)

        r = sum_t (y_t - m)(y_{t-1} - m) / sum_t (y_t - m)^2,

    with ``m`` the mean of the observed weeks, which is bounded by 1 in absolute value (Cauchy-Schwarz). It is
    multiplied by ``k / (k + shrinkage)``, where ``k`` is the number of weeks with positive demand. For
    intermittent series the information about serial dependence comes almost entirely from the non-zero weeks,
    so a series with few sales is pulled towards independence (``rho = 0``), which is also where the sample
    estimate is most biased and noisy. A series with no variation has ``rho = 0``.
    """
    if shrinkage < 0.0 or not np.isfinite(shrinkage):
        raise ValueError("shrinkage must be a finite non-negative number")
    y = np.asarray(history, dtype=np.float64)
    if y.ndim != 2:
        raise ValueError("history must have shape (n_skus, n_weeks)")
    observed = ~np.isnan(y)
    if np.any(np.isinf(y)) or np.any(y[observed] < 0.0):
        raise ValueError("history must contain non-negative finite demand or NaN for missing weeks")

    count = observed.sum(axis=1)
    mean = np.where(count > 0, np.nansum(y, axis=1) / np.maximum(count, 1), 0.0)
    centred = np.where(observed, y - mean[:, None], 0.0)
    numerator = np.sum(centred[:, 1:] * centred[:, :-1], axis=1)
    denominator = np.sum(centred**2, axis=1)
    r = np.divide(numerator, denominator, out=np.zeros_like(numerator), where=denominator > 0.0)
    # An all-zero series already has r = 0, so the 0/0 weight at shrinkage = 0 is irrelevant and set to 0.
    positive_weeks = np.sum(observed & (np.nan_to_num(y) > 0.0), axis=1).astype(np.float64)
    pseudo_total = positive_weeks + shrinkage
    weight = np.divide(positive_weeks, pseudo_total, out=np.zeros_like(r), where=pseudo_total > 0.0)
    rho: FloatArray = np.clip(r * weight, -1.0, 1.0)
    return rho
