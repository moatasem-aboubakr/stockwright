"""Conformal calibration layer (ARCHITECTURE §3.5; PREREGISTRATION §6; ADR-0005).

For each level τ and bin b the offset ``c_{τ,b}`` is the finite-sample conformal quantile of the normalised
residuals ``r = (y - q̂_τ) / s`` that fall in the bin: the order statistic of rank ``ceil((n+1)τ)`` for
τ >= 0.5 and ``floor((n+1)τ)`` for τ < 0.5, clamped to [1, n] (split conformal, Vovk et al., 2005; Romano,
Patterson & Candès, 2019, "Conformalized quantile regression"). ``s`` is the SKU's normalising scale at the
forecast origin (:func:`normalising_scale`, the ``cal_scale`` column of a Scored frame); a missing or zero
scale counts as one unit (:func:`calibration_scale`). The calibrated quantile is ``max(0, q̂_τ + c_{τ,b} s)``,
then the levels are sorted. For a point model (every q̂_τ equal) this is the empirical distribution of scaled
residuals around the point forecast, rescaled to the SKU.

Normalising makes the offsets scale-free (normalised conformal prediction; Lei, G'Sell, Rinaldo, Tibshirani &
Wasserman, 2018, "Distribution-free predictive inference for regression", §5.2). A bin pools SKUs of very
different volume, so offsets in demand units would give a SKU selling a few units a week the residual
quantiles of SKUs selling hundreds, and the reverse. ``normalise=False`` keeps offsets in demand units; it is
only used for calibrators stored in format 1, before normalisation was introduced.

The normalising scale is the mean absolute one-step naive error over the weeks up to the origin, with each
step winsorised at ``WINSOR_MULTIPLE`` (3) times the median of the SKU's non-zero steps. It is deliberately
not ``metrics.metric_scale`` (the fev-bench scale of the scaled metrics, the ``scale`` column): one
wholesale-sized week enters that mean twice and never leaves it, and since every calibrated offset is
multiplied by ``s``, a single historical spike multiplied a SKU's upper quantiles and its order-up-to level
several times over. ``experiments/studies/calibration_scale.py`` compares candidate scales on synthetic lumpy
SKUs with known demand; its results and the choice are summarised in docs/models/MODEL_CARD.md.

Variants:

- ``none``: forecasts pass through unchanged;
- ``global``: one bin over all SKUs and horizons;
- ``mondrian``: one bin per (Syntetos-Boylan class, horizon). A bin with fewer than ``min_bin_size``
  residuals falls back to the horizon-only bin and, if that is also too small, to the global bin, which is
  used whatever its size (with very few residuals the extreme ranks clamp to the sample extremes and the
  finite-sample guarantee no longer holds);
- ``tracking``: the ``mondrian`` offsets refined by online quantile tracking (Angelopoulos, Candès &
  Tibshirani, 2023, "Conformal PID control for time series prediction", the quantile-tracking P term). Each
  bin's offset starts at its conformal value and takes one step per target week, in time order,
  ``c ← c + η (τ - mean_week 1{r <= c})``, with step ``η = tracking_step * bin scale`` and bin scale the mean
  absolute residual of the bin (over its rows and levels). The step is a pinball-loss gradient step: weeks
  with too many misses above raise the offset, weeks with too few lower it. Averaging over the week's rows
  makes the result independent of row order.

Residuals must come from past origins whose target week is already observed; the backtest harness selects
them (``backtest.calibration_window``).
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any, Final, Literal, Self, cast

import numpy as np
import pandas as pd
from numpy.typing import ArrayLike

from stockwright.ml.constants import DEMAND_CLASSES, LEVELS, level_cols, quantile_matrix
from stockwright.ml.models.base import check_levels

Variant = Literal["none", "global", "mondrian", "tracking"]
VARIANTS: Final[tuple[Variant, ...]] = ("none", "global", "mondrian", "tracking")
# Format history: 1 stored offsets in demand units (still read, with ``normalise=False``); 2 normalised by
# the unwinsorised metric scale and was never released (not read: its offsets mean something else); 3
# normalises by ``normalising_scale``.
FORMAT_VERSION: Final[int] = 3
_LEGACY_FORMAT: Final[int] = 1
CAL_SCALE_COLUMN: Final[str] = "cal_scale"
# Steps larger than this multiple of the median non-zero step are clipped before averaging.
WINSOR_MULTIPLE: Final[float] = 3.0
# (n + 1) τ is computed in floating point, where e.g. 100 * 0.9 = 90.00000000000001; ranks are rounded
# against this tolerance so that exact products are not pushed to the next integer.
_RANK_TOLERANCE: Final[float] = 1e-9


def conformal_ranks(n: int, levels: Sequence[float]) -> np.ndarray:
    """1-based ranks of the conformal order statistic for each level, clamped to [1, n]."""
    if n < 1:
        raise ValueError("need at least one residual")
    tau = np.asarray(levels, dtype=np.float64)
    position = (n + 1) * tau
    rank = np.where(
        tau >= 0.5, np.ceil(position - _RANK_TOLERANCE), np.floor(position + _RANK_TOLERANCE)
    ).astype(np.int64)
    return np.clip(rank, 1, n)


def normalising_scale(demand: pd.DataFrame, cutoff: pd.Timestamp) -> pd.Series:
    """Per-SKU normalising scale from weeks <= ``cutoff`` (see the module docstring), named ``cal_scale``.

    Every SKU with a week at or before the cutoff gets an entry; it is NaN when the SKU has fewer than two
    weeks or no non-zero step (``calibration_scale`` then counts it as one unit).
    """
    window = demand.loc[demand["week"] <= cutoff, ["sku", "week", "y"]].sort_values(["sku", "week"])
    skus = pd.Index(window["sku"].astype(str).unique(), name="sku").sort_values()
    steps = pd.DataFrame(
        {"sku": window["sku"].astype(str), "d": window.groupby("sku", sort=True)["y"].diff().abs()}
    ).dropna()
    cap = steps.loc[steps["d"] > 0].groupby("sku")["d"].median() * WINSOR_MULTIPLE
    clipped: pd.Series = steps["d"].clip(upper=steps["sku"].map(cap).fillna(0.0))
    scale: pd.Series = clipped.groupby(steps["sku"]).mean().reindex(skus)
    return scale.where(scale > 0).astype(np.float64).rename(CAL_SCALE_COLUMN)


def calibration_scale(scale: ArrayLike) -> np.ndarray:
    """Per-row normalising scale: ``scale`` where it is finite and positive, else 1 (one unit of demand)."""
    s = np.asarray(scale, dtype=np.float64)
    return np.where(np.isfinite(s) & (s > 0.0), s, 1.0)


def conformal_offsets(residuals: np.ndarray, levels: Sequence[float]) -> np.ndarray:
    """Per-level conformal quantile of a residual matrix of shape (n, len(levels))."""
    R = np.sort(np.asarray(residuals, dtype=np.float64), axis=0)
    ranks = conformal_ranks(R.shape[0], levels)
    return np.asarray(R[ranks - 1, np.arange(R.shape[1])], dtype=np.float64)


@dataclass(frozen=True)
class BinOffsets:
    """Offsets of one bin: residual count and one offset per level."""

    n: int
    offsets: tuple[float, ...]


class Calibrator:
    """Fit offsets on past residuals, then shift new forecasts (see the module docstring)."""

    def __init__(
        self,
        variant: Variant = "mondrian",
        levels: Sequence[float] = LEVELS,
        min_bin_size: int = 50,
        tracking_step: float = 0.05,
        normalise: bool = True,
    ) -> None:
        if variant not in VARIANTS:
            raise ValueError(f"unknown calibration variant {variant!r}; expected one of {VARIANTS}")
        tau = check_levels(levels)
        if min_bin_size < 1 or not (math.isfinite(tracking_step) and tracking_step > 0):
            raise ValueError("min_bin_size must be positive and tracking_step a positive number")
        self.variant: Variant = variant
        self.levels = tau
        self.min_bin_size = min_bin_size
        self.tracking_step = tracking_step
        self.normalise = normalise
        self.fitted = False
        self.global_bin: BinOffsets | None = None
        self.horizon_bins: dict[int, BinOffsets] = {}
        self.class_horizon_bins: dict[tuple[str, int], BinOffsets] = {}

    # ----------------------------------------------------------------------------------------------- fitting

    def fit(self, scored: pd.DataFrame) -> Self:
        """Estimate offsets from a Scored frame of past forecasts (needs ``y``, ``h``, quantile columns,
        ``cal_scale`` when normalising, and ``cls`` and ``week`` for the binned variants)."""
        self.global_bin = None
        self.horizon_bins, self.class_horizon_bins = {}, {}
        if self.variant == "none":
            self.fitted = True
            return self
        missing = [c for c in self._required_columns() if c not in scored.columns]
        if missing:
            raise ValueError(f"scored frame lacks columns {missing}")
        if scored.empty:
            raise ValueError("cannot calibrate without residuals")
        R = scored["y"].to_numpy(dtype=np.float64)[:, None] - quantile_matrix(scored, self.levels)
        if not np.isfinite(R).all():
            raise ValueError("residuals must be finite (missing actuals or quantiles?)")
        if self.normalise:
            R = R / calibration_scale(scored[CAL_SCALE_COLUMN].to_numpy(dtype=np.float64))[:, None]

        self.global_bin = self._bin(scored, R, np.ones(len(scored), dtype=bool))
        if self.variant in ("mondrian", "tracking"):
            h = scored["h"].to_numpy(dtype=np.int64)
            for value in np.unique(h):
                mask = h == value
                if mask.sum() >= self.min_bin_size:
                    self.horizon_bins[int(value)] = self._bin(scored, R, mask)
            keys = pd.DataFrame({"cls": scored["cls"].to_numpy(dtype=object), "h": h})
            for key, positions in keys.groupby(["cls", "h"], sort=True, dropna=True).indices.items():
                c, value = cast(tuple[Any, Any], key)
                if len(positions) >= self.min_bin_size:
                    mask = np.zeros(len(scored), dtype=bool)
                    mask[positions] = True
                    self.class_horizon_bins[(str(c), int(value))] = self._bin(scored, R, mask)
        self.fitted = True
        return self

    def _required_columns(self) -> list[str]:
        needed = ["y", "h", *level_cols(self.levels)]
        if self.normalise:
            needed.append(CAL_SCALE_COLUMN)
        if self.variant in ("mondrian", "tracking"):
            needed.append("cls")
        if self.variant == "tracking":
            needed.append("week")
        return needed

    def _bin(self, scored: pd.DataFrame, R: np.ndarray, mask: np.ndarray) -> BinOffsets:
        residuals = R[mask]
        offsets = conformal_offsets(residuals, self.levels)
        if self.variant == "tracking":
            offsets = self._track(offsets, residuals, scored["week"].to_numpy()[mask])
        return BinOffsets(n=int(mask.sum()), offsets=tuple(float(c) for c in offsets))

    def _track(self, start: np.ndarray, residuals: np.ndarray, weeks: np.ndarray) -> np.ndarray:
        tau = np.asarray(self.levels, dtype=np.float64)
        step = self.tracking_step * float(np.abs(residuals).mean())
        offsets = start.copy()
        week_ids = pd.factorize(weeks, sort=True)[0]
        for week in range(week_ids.max() + 1):
            covered = (residuals[week_ids == week] <= offsets).mean(axis=0)
            offsets = offsets + step * (tau - covered)
        return offsets

    # --------------------------------------------------------------------------------------------- applying

    def offsets_for(self, cls: str | None, h: int) -> BinOffsets:
        """Offsets used for a forecast row of class ``cls`` at horizon ``h`` (after the fallbacks)."""
        if not self.fitted or self.global_bin is None:
            raise RuntimeError("calibrator is not fitted (or variant 'none' has no offsets)")
        if self.variant == "global":
            return self.global_bin
        if cls is not None and (cls, h) in self.class_horizon_bins:
            return self.class_horizon_bins[(cls, h)]
        return self.horizon_bins.get(h, self.global_bin)

    def apply(
        self,
        forecast: pd.DataFrame,
        classes: Mapping[str, str],
        scales: Mapping[str, float] | None = None,
    ) -> pd.DataFrame:
        """Calibrated copy of ``forecast``: quantile columns shifted, clipped at 0 and sorted across levels.

        ``classes`` maps each SKU to its Syntetos-Boylan class at the forecast origin (used by ``mondrian``
        and ``tracking``; every SKU of the forecast must be present). ``scales`` maps each SKU to its
        normalising scale at the forecast origin (:func:`normalising_scale`; NaN is allowed and counts as 1);
        it is required when the calibrator normalises, and every SKU of the forecast must be present. Other
        columns are kept as they are.
        """
        if not self.fitted:
            raise RuntimeError("calibrator is not fitted")
        out = forecast.copy()
        if self.variant == "none" or out.empty:
            return out
        skus = out["sku"].astype(str)
        row_scale: np.ndarray | None = None
        if self.normalise:
            if scales is None:
                raise ValueError("a normalising calibrator needs the SKUs' scales")
            _require_skus(skus, scales, "normalising scale")
            row_scale = calibration_scale(skus.map(dict(scales)).to_numpy(dtype=np.float64))
        if self.variant == "global":
            offsets = self.offsets_for(None, 0).offsets  # one bin for every row
            C = np.broadcast_to(np.asarray(offsets), (len(out), len(self.levels)))
        else:
            _require_skus(skus, classes, "demand class")
            keys = pd.MultiIndex.from_arrays([skus.map(classes), out["h"].astype(np.int64)])
            unique = keys.unique()
            table = np.array([self.offsets_for(str(c), int(h)).offsets for c, h in unique], dtype=np.float64)
            C = table[unique.get_indexer(keys)]
        if row_scale is not None:
            C = C * row_scale[:, None]
        Q = quantile_matrix(out, self.levels) + C
        out[level_cols(self.levels)] = np.sort(np.maximum(Q, 0.0), axis=1)
        return out

    # ------------------------------------------------------------------------------------------ persistence

    def to_dict(self) -> dict[str, Any]:
        def encode(b: BinOffsets) -> dict[str, Any]:
            return {"n": b.n, "offsets": list(b.offsets)}

        return {
            "format": FORMAT_VERSION,
            "variant": self.variant,
            "levels": list(self.levels),
            "min_bin_size": self.min_bin_size,
            "tracking_step": self.tracking_step,
            "normalise": self.normalise,
            "fitted": self.fitted,
            "global": None if self.global_bin is None else encode(self.global_bin),
            "horizon": [{"h": h, **encode(b)} for h, b in sorted(self.horizon_bins.items())],
            "class_horizon": [
                {"cls": c, "h": h, **encode(b)} for (c, h), b in sorted(self.class_horizon_bins.items())
            ],
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Calibrator:
        version = data.get("format")
        if version not in (FORMAT_VERSION, _LEGACY_FORMAT):
            raise ValueError(f"unsupported calibrator format {version!r}")
        normalise = data["normalise"] if version == FORMAT_VERSION else False
        if not isinstance(normalise, bool):
            raise ValueError("malformed calibrator: 'normalise' must be a boolean")
        calibrator = cls(
            variant=cast(Variant, data["variant"]),
            levels=data["levels"],
            min_bin_size=int(data["min_bin_size"]),
            tracking_step=float(data["tracking_step"]),
            normalise=normalise,
        )
        width = len(calibrator.levels)

        def decode(item: Mapping[str, Any]) -> BinOffsets:
            offsets = tuple(float(c) for c in item["offsets"])
            if len(offsets) != width or not all(math.isfinite(c) for c in offsets) or int(item["n"]) < 1:
                raise ValueError("malformed calibration bin")
            return BinOffsets(n=int(item["n"]), offsets=offsets)

        calibrator.fitted = bool(data["fitted"])
        calibrator.global_bin = None if data["global"] is None else decode(data["global"])
        calibrator.horizon_bins = {int(item["h"]): decode(item) for item in data["horizon"]}
        bins: dict[tuple[str, int], BinOffsets] = {}
        for item in data["class_horizon"]:
            if item["cls"] not in DEMAND_CLASSES:
                raise ValueError(f"unknown demand class {item['cls']!r}")
            bins[(str(item["cls"]), int(item["h"]))] = decode(item)
        calibrator.class_horizon_bins = bins
        if calibrator.fitted and calibrator.variant != "none" and calibrator.global_bin is None:
            raise ValueError("a fitted calibrator needs global offsets")
        return calibrator


def _require_skus(skus: pd.Series, mapping: Mapping[str, Any], what: str) -> None:
    missing = sorted(set(skus) - set(mapping))
    if missing:
        raise ValueError(f"no {what} for SKUs {missing[:5]} (and {max(0, len(missing) - 5)} more)")
