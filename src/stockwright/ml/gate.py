"""Champion/challenger promotion gate with alpha spending, and its A/A and power harness.

ARCHITECTURE §3.9, PREREGISTRATION §8 H4. The evidence at a look is the per-origin difference
``d_t = mean_i (loss_champion[t, i] - loss_challenger[t, i])`` (positive means the challenger is better). The
gate tests H0: ``E[d] <= 0`` against H1: ``E[d] > 0`` with a moving-block bootstrap of the mean of ``d``
(blocks keep the serial dependence of overlapping forecast horizons). Look ``k = 1, 2, ...`` of a challenger
lineage is tested at ``alpha_k = alpha * 2**-k``; since ``sum_k alpha * 2**-k <= alpha``, the lineage's
family-wise false-promotion rate is at most ``alpha`` however many looks are taken.
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal

import numpy as np
from numpy.typing import ArrayLike, NDArray
from scipy import stats

from stockwright.ml.constants import SEED

FloatArray = NDArray[np.float64]
IntArray = NDArray[np.int64]
Decision = Literal["promote", "keep", "insufficient_data"]


@dataclass(frozen=True)
class GateResult:
    """Outcome of one gate look.

    ``statistic`` is the mean per-origin loss difference (champion - challenger). ``ci`` is the bootstrap-t
    interval at confidence ``1 - 2 * alpha_k``, so its lower end is the one-sided bound matching the test.
    """

    statistic: float
    p_value: float
    alpha_k: float
    ci: tuple[float, float]
    decision: Decision
    n_origins: int


def alpha_at_look(alpha: float, look: int) -> float:
    """Significance level spent at look ``look >= 1``: ``alpha * 2**-look``."""
    if not 0.0 < alpha < 1.0:
        raise ValueError("alpha must lie strictly inside (0, 1)")
    if look < 1:
        raise ValueError("look numbering starts at 1")
    return alpha * 2.0**-look


def _per_origin_difference(loss_champion: ArrayLike, loss_challenger: ArrayLike) -> FloatArray:
    champion = np.asarray(loss_champion, dtype=np.float64)
    challenger = np.asarray(loss_challenger, dtype=np.float64)
    if champion.ndim != 2 or champion.shape != challenger.shape:
        raise ValueError("loss matrices must both have shape (n_origins, n_skus)")
    if np.any(np.isinf(champion)) or np.any(np.isinf(challenger)):
        raise ValueError("losses must be finite (NaN marks a missing SKU-origin)")
    paired = ~(np.isnan(champion) | np.isnan(challenger))
    count = paired.sum(axis=1)
    if np.any(count == 0):
        raise ValueError("every origin needs at least one SKU scored by both models")
    difference = np.where(paired, champion - challenger, 0.0)
    result: FloatArray = difference.sum(axis=1) / count
    return result


def gate_test(
    loss_champion: ArrayLike,
    loss_challenger: ArrayLike,
    *,
    look: int,
    alpha: float = 0.05,
    block: int = 3,
    n_boot: int = 5000,
    seed: int | np.random.Generator = SEED,
) -> GateResult:
    """One gate look on loss matrices of shape ``(T, n)`` (origins x SKUs; NaN marks unscored cells).

    Studentised moving-block bootstrap (Kunsch 1989; Gotze & Kunsch 1996). With ``b = block``, the
    ``T - b + 1`` overlapping block means ``beta_s`` of ``d`` give the centre ``c = mean(beta_s)`` (the exact
    bootstrap expectation of a mean of whole blocks) and the standard error of the observed mean
    ``se = sqrt(b / T * mean((beta_s - c)**2))``. Each resample draws ``k = T // b`` blocks uniformly; its
    pivot is ``(m* - c) / se*`` with ``m*`` the mean and ``se*`` the standard error of the ``k`` drawn block
    means. The p-value is ``(1 + #{pivot* >= d_bar / se}) / (1 + B)``.

    A resample that draws the same block every time has no studentiser; its pivot is ``+-inf`` (0 when it
    reproduces the centre). This is deliberately conservative: each block is drawn ``k`` times with
    probability ``(T - b + 1)**-k`` and at least one block mean exceeds the centre, so the *expected* p-value
    is at least ``(T - b + 1)**-k``. The floor holds in expectation only; the realised p-value varies with the
    ``n_boot`` resamples. With ``b = 3`` and two blocks per resample (``T = 6, 7, 8``) the expected floor is
    1/16, 1/25 and 1/36. At ``T = 6, 7`` it is above ``alpha_1 = 0.025`` and the gate cannot promote. At
    ``T = 8`` the floor (0.028) is barely above ``alpha_1``: with one block mean above the centre and
    ``n_boot = 5000``, the smallest p-value over 300 seeds was 0.022, and 25 of the 300 seeds (8 %) promoted.
    Promotions at ``T = 8`` are possible but rare. From ``T = 9`` (three blocks per resample, floor 1/343) the
    gate can promote normally. The floor needs a block mean above the centre, so it does not cover the case
    where every block mean is exactly equal (e.g. a constant loss difference): there is no variance to
    bootstrap, the sign alone decides (``p = 1 / (1 + B)`` for a positive mean), and the gate promotes at any
    ``T >= 2 * b``. Dropping the degenerate resamples instead leaves a bootstrap distribution with
    a handful of support points that promotes an equal challenger several times more often than ``alpha_k``.

    Studentising matters at the handful of origins the gate sees: an unstudentised percentile bootstrap
    ignores the uncertainty of the variance itself and promotes far more often than ``alpha_k`` under the
    null. With fewer than ``2 * block`` origins there are not two blocks to resample and the decision is
    ``insufficient_data``.
    """
    alpha_k = alpha_at_look(alpha, look)
    if block < 1:
        raise ValueError("block must be at least 1")
    if n_boot < 1:
        raise ValueError("n_boot must be at least 1")
    d = _per_origin_difference(loss_champion, loss_challenger)
    n_origins = int(d.size)
    statistic = float(d.mean()) if n_origins else float("nan")
    if n_origins < 2 * block:
        return GateResult(
            statistic=statistic,
            p_value=float("nan"),
            alpha_k=alpha_k,
            ci=(float("nan"), float("nan")),
            decision="insufficient_data",
            n_origins=n_origins,
        )

    rng = seed if isinstance(seed, np.random.Generator) else np.random.default_rng(seed)
    block_means = np.convolve(d, np.full(block, 1.0 / block), mode="valid")
    centre = float(block_means.mean())
    std_error = float(np.sqrt(block / n_origins * np.mean((block_means - centre) ** 2)))
    if std_error == 0.0:
        # All blocks have the same mean, so every resample reproduces it: the sign is the only evidence.
        p_value = 1.0 / (1.0 + n_boot) if statistic > 0.0 else 1.0
        ci = (statistic, statistic)
    else:
        n_blocks = n_origins // block
        drawn = block_means[rng.integers(0, block_means.size, size=(n_boot, n_blocks))]
        deviation = drawn.mean(axis=1) - centre
        boot_std_error = drawn.std(axis=1, ddof=1) / np.sqrt(n_blocks)
        defined = boot_std_error > 0.0
        pivots = np.zeros(n_boot)
        pivots[defined] = deviation[defined] / boot_std_error[defined]
        pivots[~defined & (deviation > 0.0)] = np.inf
        pivots[~defined & (deviation < 0.0)] = -np.inf
        p_value = (1.0 + float(np.sum(pivots >= statistic / std_error))) / (1.0 + n_boot)
        upper, lower = np.quantile(pivots, [1.0 - alpha_k, alpha_k], method="inverted_cdf")
        ci = (statistic - float(upper) * std_error, statistic - float(lower) * std_error)
    return GateResult(
        statistic=statistic,
        p_value=p_value,
        alpha_k=alpha_k,
        ci=ci,
        decision="promote" if p_value <= alpha_k else "keep",
        n_origins=n_origins,
    )


def _clopper_pearson(successes: int, trials: int, confidence: float = 0.95) -> tuple[float, float]:
    """Exact binomial interval from beta quantiles (Clopper & Pearson 1934)."""
    tail = (1.0 - confidence) / 2.0
    low = 0.0 if successes == 0 else float(stats.beta.ppf(tail, successes, trials - successes + 1))
    if successes == trials:
        return low, 1.0
    high = float(stats.beta.ppf(1.0 - tail, successes + 1, trials - successes))
    return low, high


@dataclass(frozen=True, eq=False)
class AAResult:
    """Promotions among ``n_replays`` gate runs on exchangeable arms, with a 95 % Clopper-Pearson interval."""

    n_replays: int
    promotions: int
    ci: tuple[float, float]
    p_values: FloatArray

    @property
    def rate(self) -> float:
        return self.promotions / self.n_replays


@dataclass(frozen=True, eq=False)
class PowerCurve:
    """Promotion rate per injected relative improvement, with 95 % Clopper-Pearson intervals ``(k, 2)``."""

    improvements: FloatArray
    n_replays: int
    promotions: IntArray
    ci: FloatArray

    @property
    def power(self) -> FloatArray:
        return self.promotions / self.n_replays


def _validated_pair(loss_a: ArrayLike, loss_b: ArrayLike) -> tuple[FloatArray, FloatArray]:
    a = np.asarray(loss_a, dtype=np.float64)
    b = np.asarray(loss_b, dtype=np.float64)
    if a.ndim != 2 or a.shape != b.shape:
        raise ValueError("loss matrices must both have shape (n_origins, n_skus)")
    return a, b


def _replay_promotions(
    a: FloatArray,
    b: FloatArray,
    improvements: FloatArray,
    n_replays: int,
    rng: np.random.Generator,
    *,
    look: int,
    alpha: float,
    block: int,
    n_boot: int,
) -> tuple[IntArray, FloatArray]:
    """Run the gate ``n_replays`` times per improvement and return promotion counts and the p-values.

    Each replay swaps the two arms of every SKU independently with probability 1/2 (exchangeable when the arms
    are equally good), then scales the challenger's losses by ``1 - improvement``. The same swaps and
    bootstrap streams are reused across improvements, so the curve differs only by the injected effect.
    """
    if n_replays < 1:
        raise ValueError("n_replays must be at least 1")
    promotions = np.zeros(improvements.size, dtype=np.int64)
    p_values = np.empty((improvements.size, n_replays))
    for r, child in enumerate(rng.spawn(n_replays)):
        swap = child.random(a.shape[1]) < 0.5
        champion = np.where(swap, b, a)
        challenger = np.where(swap, a, b)
        boot_seed = int(child.integers(0, 2**63 - 1))
        for k, improvement in enumerate(improvements):
            result = gate_test(
                champion,
                challenger * (1.0 - improvement),
                look=look,
                alpha=alpha,
                block=block,
                n_boot=n_boot,
                seed=boot_seed,
            )
            p_values[k, r] = result.p_value
            promotions[k] += result.decision == "promote"
    return promotions, p_values


def aa_replay(
    loss_a: ArrayLike,
    loss_b: ArrayLike,
    n_replays: int,
    rng: np.random.Generator,
    *,
    look: int = 1,
    alpha: float = 0.05,
    block: int = 3,
    n_boot: int = 5000,
) -> AAResult:
    """False-promotion rate of the gate on two equally good arms (PREREGISTRATION §8 H4).

    The per-SKU swap is an exact null only if neither arm is persistently better on particular SKUs. If arm
    ``a`` is better on some SKUs and ``b`` on others in every origin, a swapped challenger is genuinely better
    on future origins of those SKUs and the measured rate exceeds the gate's false-promotion rate.
    """
    a, b = _validated_pair(loss_a, loss_b)
    promotions, p_values = _replay_promotions(
        a, b, np.zeros(1), n_replays, rng, look=look, alpha=alpha, block=block, n_boot=n_boot
    )
    count = int(promotions[0])
    return AAResult(
        n_replays=n_replays, promotions=count, ci=_clopper_pearson(count, n_replays), p_values=p_values[0]
    )


def power_curve(
    loss_a: ArrayLike,
    loss_b: ArrayLike,
    improvements: Sequence[float],
    n_replays: int,
    rng: np.random.Generator,
    *,
    look: int = 1,
    alpha: float = 0.05,
    block: int = 3,
    n_boot: int = 5000,
) -> PowerCurve:
    """Promotion rate when the challenger's losses are multiplied by ``1 - improvement`` (e.g. 0.05, 0.10).

    ``loss_a`` and ``loss_b`` are two equally good arms (for example two seeds or two calibration windows of
    the champion), so that each replay has realistic noise; improvement 0 reproduces ``aa_replay``.
    """
    a, b = _validated_pair(loss_a, loss_b)
    effects = np.asarray(improvements, dtype=np.float64)
    if effects.ndim != 1 or effects.size == 0 or np.any(effects < 0.0) or np.any(effects >= 1.0):
        raise ValueError("improvements must be a non-empty sequence of values in [0, 1)")
    promotions, _ = _replay_promotions(
        a, b, effects, n_replays, rng, look=look, alpha=alpha, block=block, n_boot=n_boot
    )
    ci = np.array([_clopper_pearson(int(k), n_replays) for k in promotions])
    return PowerCurve(improvements=effects, n_replays=n_replays, promotions=promotions, ci=ci)
