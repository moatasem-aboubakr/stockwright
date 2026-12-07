"""Inference for forecast comparisons (ARCHITECTURE §3.7; PREREGISTRATION §9)."""

from __future__ import annotations

import itertools
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Final, Literal

import numpy as np
import pandas as pd
from scipy import stats as sps

from stockwright.ml.constants import SEED

Alternative = Literal["two-sided", "less", "greater"]
# Resample means are computed in blocks so memory stays ~O(_CELLS_PER_BLOCK) whatever n and the unit count.
_CELLS_PER_BLOCK: Final[int] = 4_000_000


@dataclass(frozen=True)
class BootstrapResult:
    estimate: float
    ci_low: float
    ci_high: float
    confidence: float
    n_units: int
    n_resamples: int

    @property
    def excludes_zero(self) -> bool:
        return self.ci_low > 0 or self.ci_high < 0


def paired_bootstrap(
    diff_by_unit: np.ndarray | pd.Series,
    n: int = 10_000,
    seed: int = SEED,
    confidence: float = 0.95,
) -> BootstrapResult:
    """Percentile bootstrap CI for the mean of per-unit paired differences.

    Each element is one resampling unit (a SKU, with all its origins and horizons already averaged into one
    difference), so dependence inside a unit is preserved. Units are drawn with replacement ``n`` times.
    """
    d = np.asarray(diff_by_unit, dtype=np.float64)
    if d.ndim != 1 or d.size < 2:
        raise ValueError("need a 1-d array with at least two units")
    if not np.isfinite(d).all():
        raise ValueError("differences must be finite; drop units without a defined difference first")
    if n < 1 or not 0 < confidence < 1:
        raise ValueError("n must be positive and confidence in (0, 1)")
    rng = np.random.default_rng(seed)
    means = np.empty(n, dtype=np.float64)
    block = max(1, _CELLS_PER_BLOCK // d.size)
    for start in range(0, n, block):
        stop = min(n, start + block)
        draws = rng.integers(0, d.size, size=(stop - start, d.size))
        means[start:stop] = d[draws].mean(axis=1)
    alpha = 1.0 - confidence
    low, high = np.quantile(means, [alpha / 2, 1 - alpha / 2])
    return BootstrapResult(
        estimate=float(d.mean()),
        ci_low=float(low),
        ci_high=float(high),
        confidence=confidence,
        n_units=d.size,
        n_resamples=n,
    )


def holm(p_values: np.ndarray | Sequence[float]) -> np.ndarray:
    """Holm (1979) step-down adjusted p-values, in the input order."""
    p = np.asarray(p_values, dtype=np.float64)
    if p.ndim != 1 or np.any((p < 0) | (p > 1)):
        raise ValueError("p-values must be a 1-d array in [0, 1]")
    m = p.size
    order = np.argsort(p, kind="stable")
    stepped = np.maximum.accumulate((m - np.arange(m)) * p[order])
    adjusted = np.empty(m, dtype=np.float64)
    adjusted[order] = np.minimum(stepped, 1.0)
    return adjusted


def wilcoxon_holm(table: pd.DataFrame, alpha: float = 0.05) -> pd.DataFrame:
    """Two-sided Wilcoxon signed-rank tests for every pair of columns, Holm-corrected across pairs.

    ``table`` has one row per unit (SKU) and one column per model (for example per-SKU SQL). Each pair uses
    the units where both values are present. Zero differences are dropped (Wilcoxon's original treatment); a
    pair whose differences are all zero has p = 1. ``median_diff`` is the median of ``model_a - model_b``.
    """
    if table.shape[1] < 2:
        raise ValueError("need at least two model columns")
    records: list[dict[str, object]] = []
    for a, b in itertools.combinations(table.columns, 2):
        pair = table[[a, b]].dropna()
        diff = (pair[a] - pair[b]).to_numpy(dtype=np.float64)
        if diff.size == 0:
            raise ValueError(f"models {a!r} and {b!r} share no unit with both values")
        if np.all(diff == 0):
            statistic, p_value = 0.0, 1.0
        else:
            test = sps.wilcoxon(diff, zero_method="wilcox", alternative="two-sided")
            statistic, p_value = float(test.statistic), float(test.pvalue)
        records.append(
            {
                "model_a": str(a),
                "model_b": str(b),
                "n": int(diff.size),
                "median_diff": float(np.median(diff)),
                "statistic": statistic,
                "p_value": p_value,
            }
        )
    result = pd.DataFrame.from_records(records)
    result["p_holm"] = holm(result["p_value"].to_numpy())
    result["reject"] = result["p_holm"] <= alpha
    return result


def clopper_pearson(k: int, n: int, confidence: float = 0.95) -> tuple[float, float]:
    """Exact two-sided Clopper-Pearson interval for a binomial proportion k/n.

    A one-sided upper bound at level 1 - alpha is the upper end of the two-sided interval at confidence
    1 - 2 alpha.
    """
    if n < 1 or not 0 <= k <= n:
        raise ValueError("need 0 <= k <= n and n >= 1")
    if not 0 < confidence < 1:
        raise ValueError("confidence must be in (0, 1)")
    alpha = 1.0 - confidence
    low = 0.0 if k == 0 else float(sps.beta.ppf(alpha / 2, k, n - k + 1))
    high = 1.0 if k == n else float(sps.beta.ppf(1 - alpha / 2, k + 1, n - k))
    return low, high


@dataclass(frozen=True)
class DMResult:
    statistic: float
    p_value: float
    mean_diff: float
    n: int
    horizon: int
    variance_truncated: bool
    """True when the rectangular long-run variance was not positive and the lag-0 variance was used."""


def dm_hln(d: np.ndarray, h: int, alternative: Alternative = "two-sided") -> DMResult:
    """Diebold-Mariano test with the Harvey, Leybourne & Newbold (1997) small-sample correction.

    ``d`` is the loss differential series (loss_a - loss_b) of h-step forecasts. The long-run variance uses
    the autocovariances up to lag h - 1 (an h-step forecast error is at most MA(h - 1)); the statistic is
    scaled by sqrt((T + 1 - 2h + h(h - 1)/T) / T) and referred to Student's t with T - 1 degrees of freedom.
    ``less`` tests whether model a has the lower expected loss.
    """
    series = np.asarray(d, dtype=np.float64)
    if series.ndim != 1 or not np.isfinite(series).all():
        raise ValueError("d must be a finite 1-d array")
    t = series.size
    if h < 1 or t < h + 2:
        raise ValueError("need h >= 1 and at least h + 2 observations")
    mean = float(series.mean())
    centred = series - mean
    gamma = np.array([centred[k:] @ centred[: t - k] / t for k in range(h)])
    long_run = gamma[0] + 2.0 * gamma[1:].sum()
    truncated = bool(long_run <= 0)
    if truncated:
        long_run = gamma[0]
    if long_run <= 0:
        raise ValueError("the loss differential is constant; the DM statistic is undefined")
    dm = mean / np.sqrt(long_run / t)
    statistic = float(dm * np.sqrt((t + 1 - 2 * h + h * (h - 1) / t) / t))
    dist = sps.t(df=t - 1)
    if alternative == "two-sided":
        p_value = float(2 * dist.sf(abs(statistic)))
    elif alternative == "less":
        p_value = float(dist.cdf(statistic))
    else:
        p_value = float(dist.sf(statistic))
    return DMResult(statistic, p_value, mean, t, h, truncated)
