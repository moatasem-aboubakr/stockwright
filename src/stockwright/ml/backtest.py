"""Rolling-origin backtest harness (ARCHITECTURE §3.6; PREREGISTRATION §3).

For every model and origin, in order:

1. refit: global models (``Forecaster.is_global``) at the first origin and every ``refit_every`` origins after
   it, local and zero-shot models at every origin, always on ``demand`` truncated to ``week <= origin``;
2. predict ``horizon`` weeks from ``demand`` truncated to ``week <= origin``.

The harness truncates before every call, whatever the model does, and the leakage tests rely on that. Raw
forecasts are joined with the actual demand of their target week and with the SKU's Syntetos-Boylan class
and metric scale at the origin (a ``Scored`` frame); forecast rows whose target week is beyond the panel
cannot be scored and are left out.

Calibration for origin k uses only residuals from the last ``calibration_window`` origins before k whose
target week is at or before origin k (:func:`calibration_window`); an origin without any such residual (the
first one) has no calibrated forecast for the fitted variants. Variant ``none`` is the raw forecast at every
origin. A model raising :class:`ModelUnavailable` is reported in ``BacktestResult.unavailable`` with the
reason and contributes no rows.
"""

from __future__ import annotations

import itertools
import time
from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any

import pandas as pd

from stockwright.ml.calibration import CAL_SCALE_COLUMN, VARIANTS, Calibrator, Variant, normalising_scale
from stockwright.ml.constants import FORECAST_KEY_COLUMNS, HORIZON, LEVELS, SEED, level_cols
from stockwright.ml.data.classify import classify
from stockwright.ml.features import require_dense_panel
from stockwright.ml.metrics import metric_scale
from stockwright.ml.models import MODEL_REGISTRY, Forecaster, ModelUnavailable


@dataclass(frozen=True)
class ModelSpec:
    """A model to backtest: registry id, constructor parameters and the label used in the ``model`` column."""

    name: str
    params: Mapping[str, Any] = field(default_factory=dict)
    label: str | None = None

    @property
    def model_id(self) -> str:
        return self.label or self.name


@dataclass(frozen=True)
class BacktestConfig:
    models: tuple[ModelSpec, ...]
    origins: tuple[pd.Timestamp, ...]
    horizon: int = HORIZON
    levels: tuple[float, ...] = LEVELS
    refit_every: int = 4
    calibration_variants: tuple[Variant, ...] = VARIANTS
    calibration_window: int = 8
    min_bin_size: int = 50
    tracking_step: float = 0.05
    seed: int = SEED

    def __post_init__(self) -> None:
        if not self.models or not self.origins:
            raise ValueError("a backtest needs at least one model and one origin")
        labels = [spec.model_id for spec in self.models]
        if len(set(labels)) != len(labels):
            raise ValueError(f"model labels must be unique, got {labels}")
        origins = [pd.Timestamp(o) for o in self.origins]
        if any(o != o.normalize() or o.day_of_week != 0 for o in origins):
            raise ValueError("origins must be Mondays at midnight")
        if any(b <= a for a, b in itertools.pairwise(origins)):
            raise ValueError("origins must be strictly increasing")
        if self.horizon < 1 or self.refit_every < 1 or self.calibration_window < 1:
            raise ValueError("horizon, refit_every and calibration_window must be positive")
        unknown = [v for v in self.calibration_variants if v not in VARIANTS]
        if unknown:
            raise ValueError(f"unknown calibration variants {unknown}")
        object.__setattr__(self, "origins", tuple(origins))
        object.__setattr__(self, "levels", tuple(float(q) for q in self.levels))


@dataclass(frozen=True)
class ModelTiming:
    """Wall-clock seconds spent in ``fit`` and ``predict`` over the whole backtest, and the call counts."""

    fit_seconds: float
    predict_seconds: float
    n_fits: int
    n_predicts: int


@dataclass(frozen=True)
class BacktestResult:
    """``raw`` and each ``calibrated[variant]`` are Scored frames; calibrated frames add a ``variant``."""

    raw: pd.DataFrame
    calibrated: dict[str, pd.DataFrame]
    timing: dict[str, ModelTiming]
    unavailable: dict[str, str]


def calibration_window(
    scored: pd.DataFrame, origin: pd.Timestamp, prior_origins: tuple[pd.Timestamp, ...], window: int
) -> pd.DataFrame:
    """Rows of ``scored`` usable to calibrate forecasts made at ``origin``.

    They come from the last ``window`` origins of ``prior_origins`` that precede ``origin``, and only those
    whose target week has been observed by ``origin`` (``week <= origin``).
    """
    origin = pd.Timestamp(origin)
    recent = sorted(o for o in prior_origins if o < origin)[-window:]
    keep = scored["origin"].isin(recent) & (scored["week"] <= origin)
    return scored.loc[keep]


def _scored_columns(levels: tuple[float, ...]) -> list[str]:
    return [*FORECAST_KEY_COLUMNS, *level_cols(levels), "y", "cls", "scale", CAL_SCALE_COLUMN]


def _run_model(
    model: Forecaster, spec: ModelSpec, demand: pd.DataFrame, config: BacktestConfig
) -> tuple[pd.DataFrame, ModelTiming]:
    fit_seconds = predict_seconds = 0.0
    n_fits = 0
    forecasts = []
    for k, origin in enumerate(config.origins):
        history = demand.loc[demand["week"] <= origin]
        if not model.is_global or k % config.refit_every == 0:
            start = time.perf_counter()
            model.fit(history, origin)
            fit_seconds += time.perf_counter() - start
            n_fits += 1
        start = time.perf_counter()
        forecast = model.predict(history, origin, config.horizon, config.levels)
        predict_seconds += time.perf_counter() - start
        forecasts.append(forecast.assign(model=spec.model_id))
    timing = ModelTiming(fit_seconds, predict_seconds, n_fits, len(config.origins))
    return pd.concat(forecasts, ignore_index=True), timing


def _score(
    forecast: pd.DataFrame,
    demand: pd.DataFrame,
    context: pd.DataFrame,
    levels: tuple[float, ...],
) -> pd.DataFrame:
    actual = demand.loc[:, ["sku", "week", "y"]]
    scored = forecast.merge(actual, on=["sku", "week"], how="inner", validate="many_to_one")
    scored = scored.merge(context, on=["origin", "sku"], how="left", validate="many_to_one")
    return scored.loc[:, _scored_columns(levels)].reset_index(drop=True)


def _origin_context(demand: pd.DataFrame, origins: tuple[pd.Timestamp, ...]) -> pd.DataFrame:
    """Class, metric scale and calibration scale of every SKU at every origin, from data at or before the
    origin (``scale`` scales the metrics; ``cal_scale`` normalises conformal residuals)."""
    pieces = []
    for origin in origins:
        parts = [classify(demand, origin), metric_scale(demand, origin), normalising_scale(demand, origin)]
        piece = pd.concat(parts, axis=1).reset_index()
        piece["origin"] = origin
        pieces.append(piece)
    context = pd.concat(pieces, ignore_index=True)
    context["origin"] = context["origin"].astype("datetime64[ns]")
    return context.loc[:, ["origin", "sku", "cls", "scale", CAL_SCALE_COLUMN]]


def _calibrate(raw: pd.DataFrame, variant: Variant, config: BacktestConfig) -> pd.DataFrame:
    pieces = []
    for origin in config.origins:
        current = raw.loc[raw["origin"] == origin]
        if current.empty:
            continue
        if variant == "none":
            pieces.append(current.assign(variant=variant))
            continue
        residuals = calibration_window(raw, origin, config.origins, config.calibration_window)
        if residuals.empty:
            continue
        calibrator = Calibrator(variant, config.levels, config.min_bin_size, config.tracking_step).fit(
            residuals
        )
        classes = dict(zip(current["sku"], current["cls"], strict=True))
        scales = dict(zip(current["sku"], current[CAL_SCALE_COLUMN], strict=True))
        pieces.append(calibrator.apply(current, classes, scales).assign(variant=variant))
    if not pieces:
        return pd.DataFrame(columns=[*_scored_columns(config.levels), "variant"])
    return pd.concat(pieces, ignore_index=True)


def run_backtest(
    demand: pd.DataFrame,
    config: BacktestConfig,
    *,
    registry: Mapping[str, type[Forecaster]] = MODEL_REGISTRY,
) -> BacktestResult:
    """Run every model of ``config`` over its origins (see the module docstring); one tenant's demand."""
    demand = require_dense_panel(demand)
    unknown = [spec.name for spec in config.models if spec.name not in registry]
    if unknown:
        raise ValueError(f"unknown models {unknown}; registered: {sorted(registry)}")
    if demand.empty or config.origins[-1] > demand["week"].max():
        raise ValueError("every origin must be within the demand panel")
    context = _origin_context(demand, config.origins)

    raw_frames: list[pd.DataFrame] = []
    calibrated: dict[str, list[pd.DataFrame]] = {v: [] for v in config.calibration_variants}
    timing: dict[str, ModelTiming] = {}
    unavailable: dict[str, str] = {}
    for spec in config.models:
        cls = registry[spec.name]
        params = dict(spec.params)
        if cls.stochastic:
            params.setdefault("seed", config.seed)
        try:
            forecast, timing[spec.model_id] = _run_model(cls(**params), spec, demand, config)
        except ModelUnavailable as exc:
            unavailable[spec.model_id] = str(exc)
            continue
        raw = _score(forecast, demand, context, config.levels)
        raw_frames.append(raw)
        for variant in config.calibration_variants:
            frame = _calibrate(raw, variant, config)
            if not frame.empty:
                calibrated[variant].append(frame)

    columns = _scored_columns(config.levels)
    raw_all = pd.concat(raw_frames, ignore_index=True) if raw_frames else pd.DataFrame(columns=columns)
    calibrated_all = {
        variant: (
            pd.concat(frames, ignore_index=True) if frames else pd.DataFrame(columns=[*columns, "variant"])
        )
        for variant, frames in calibrated.items()
    }
    return BacktestResult(raw=raw_all, calibrated=calibrated_all, timing=timing, unavailable=unavailable)


__all__ = [
    "BacktestConfig",
    "BacktestResult",
    "ModelSpec",
    "ModelTiming",
    "calibration_window",
    "run_backtest",
]
