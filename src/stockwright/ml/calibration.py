"""Conformal calibration layer (ARCHITECTURE §3.5; PREREGISTRATION §6; ADR-0005).

For each level τ and bin b the offset ``c_{τ,b}`` is the finite-sample conformal quantile of the residuals
``r = y - q̂_τ`` that fall in the bin: the order statistic of rank ``ceil((n+1)τ)`` for τ >= 0.5 and
``floor((n+1)τ)`` for τ < 0.5, clamped to [1, n] (split conformal, Vovk et al., 2005; Romano, Patterson &
Candès, 2019, "Conformalized quantile regression"). The calibrated quantile is ``max(0, q̂_τ + c_{τ,b})``,
then the levels are sorted. For a point model (every q̂_τ equal) this is the empirical residual distribution
around the point forecast.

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

from stockwright.ml.constants import DEMAND_CLASSES, LEVELS, level_cols, quantile_matrix
from stockwright.ml.models.base import check_levels

Variant = Literal["none", "global", "mondrian", "tracking"]
VARIANTS: Final[tuple[Variant, ...]] = ("none", "global", "mondrian", "tracking")
FORMAT_VERSION: Final[int] = 1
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
        self.fitted = False
        self.global_bin: BinOffsets | None = None
        self.horizon_bins: dict[int, BinOffsets] = {}
        self.class_horizon_bins: dict[tuple[str, int], BinOffsets] = {}

    # ----------------------------------------------------------------------------------------------- fitting

    def fit(self, scored: pd.DataFrame) -> Self:
        """Estimate offsets from a Scored frame of past forecasts (needs ``y``, ``h``, quantile columns, and
        ``cls`` and ``week`` for the binned variants)."""
        self.global_bin = None
        self.horizon_bins, self.class_horizon_bins = {}, {}
        if self.variant == "none":
            self.fitted = True
            return self
        needed = ["y", "h", *level_cols(self.levels)]
        if self.variant in ("mondrian", "tracking"):
            needed.append("cls")
        if self.variant == "tracking":
            needed.append("week")
        missing = [c for c in needed if c not in scored.columns]
        if missing:
            raise ValueError(f"scored frame lacks columns {missing}")
        if scored.empty:
            raise ValueError("cannot calibrate without residuals")
        R = scored["y"].to_numpy(dtype=np.float64)[:, None] - quantile_matrix(scored, self.levels)
        if not np.isfinite(R).all():
            raise ValueError("residuals must be finite (missing actuals or quantiles?)")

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

    def apply(self, forecast: pd.DataFrame, classes: Mapping[str, str]) -> pd.DataFrame:
        """Calibrated copy of ``forecast``: quantile columns shifted, clipped at 0 and sorted across levels.

        ``classes`` maps each SKU to its Syntetos-Boylan class at the forecast origin (used by ``mondrian``
        and ``tracking``; every SKU of the forecast must be present). Other columns are kept as they are.
        """
        if not self.fitted:
            raise RuntimeError("calibrator is not fitted")
        out = forecast.copy()
        if self.variant == "none" or out.empty:
            return out
        if self.variant == "global":
            offsets = self.offsets_for(None, 0).offsets  # one bin for every row
            C = np.broadcast_to(np.asarray(offsets), (len(out), len(self.levels)))
        else:
            skus = out["sku"].astype(str)
            missing = sorted(set(skus) - set(classes))
            if missing:
                raise ValueError(
                    f"no demand class for SKUs {missing[:5]} (and {max(0, len(missing) - 5)} more)"
                )
            keys = pd.MultiIndex.from_arrays([skus.map(classes), out["h"].astype(np.int64)])
            unique = keys.unique()
            table = np.array([self.offsets_for(str(c), int(h)).offsets for c, h in unique], dtype=np.float64)
            C = table[unique.get_indexer(keys)]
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
            "fitted": self.fitted,
            "global": None if self.global_bin is None else encode(self.global_bin),
            "horizon": [{"h": h, **encode(b)} for h, b in sorted(self.horizon_bins.items())],
            "class_horizon": [
                {"cls": c, "h": h, **encode(b)} for (c, h), b in sorted(self.class_horizon_bins.items())
            ],
        }

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> Calibrator:
        if data.get("format") != FORMAT_VERSION:
            raise ValueError(f"unsupported calibrator format {data.get('format')!r}")
        calibrator = cls(
            variant=cast(Variant, data["variant"]),
            levels=data["levels"],
            min_bin_size=int(data["min_bin_size"]),
            tracking_step=float(data["tracking_step"]),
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
