"""Forecaster interface shared by every model in the ladder (ARCHITECTURE §3.4).

The public ``fit`` and ``predict`` methods own the leakage guards and the Forecast frame contract, so model
classes only implement the estimation:

- ``fit`` truncates the Demand frame to ``week <= cutoff`` before the model sees it and records the cutoff;
- ``predict`` truncates to ``week <= origin``, refuses an origin earlier than the fit cutoff (the model would
  have seen data after the origin), checks that every SKU's series reaches the origin, and turns the model's
  values into a Forecast frame whose quantiles are sorted across levels (monotone rearrangement) and clipped
  at zero. Point models return one value per (sku, h), which fills every quantile column.

Persistence writes ``model.json`` (model id, constructor parameters, cutoff and model state) and lets a model
add LightGBM text files; nothing is pickled.
"""

from __future__ import annotations

import itertools
import json
from abc import ABC, abstractmethod
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any, ClassVar, Final, Self

import numpy as np
import pandas as pd

from stockwright.ml.constants import level_cols
from stockwright.ml.features import require_dense_panel

MODEL_FILE: Final[str] = "model.json"
FORMAT_VERSION: Final[int] = 1

JSONValue = None | bool | int | float | str | list["JSONValue"] | dict[str, "JSONValue"]


class ModelUnavailable(RuntimeError):  # noqa: N818 - name fixed by the architecture contract
    """The model family cannot run here (optional dependency or weights missing); never a silent fallback."""


def check_levels(levels: Sequence[float]) -> tuple[float, ...]:
    values = tuple(float(q) for q in levels)
    if not values or any(not 0 < q < 1 for q in values) or any(b <= a for a, b in itertools.pairwise(values)):
        raise ValueError("levels must be a non-empty, strictly increasing sequence in (0, 1)")
    return values


def sku_series(history: pd.DataFrame) -> tuple[list[str], list[np.ndarray]]:
    """Per-SKU demand arrays (first sale week ... origin) from a dense frame sorted by (sku, week)."""
    skus = history["sku"].astype(str).to_numpy()
    y = history["y"].to_numpy(dtype=np.float64)
    starts = np.flatnonzero(np.r_[True, skus[1:] != skus[:-1]])
    bounds = np.r_[starts, skus.size]
    return [str(skus[s]) for s in starts], [y[a:b] for a, b in itertools.pairwise(bounds)]


class Forecaster(ABC):
    """A demand forecaster. Subclasses set the class attributes and implement ``_predict``.

    ``is_global``: trained across SKUs, so the backtest refits it on the harness cadence; local and zero-shot
    models are refit at every origin (their ``fit`` is cheap or a no-op). ``stochastic``: training uses a
    random seed, which the harness supplies as the ``seed`` parameter.
    """

    name: ClassVar[str]
    native_quantiles: ClassVar[bool]
    is_global: ClassVar[bool] = False
    stochastic: ClassVar[bool] = False

    def __init__(self) -> None:
        self.cutoff: pd.Timestamp | None = None

    @abstractmethod
    def params(self) -> dict[str, JSONValue]:
        """Constructor keyword arguments, JSON-serialisable; ``type(self)(**params())`` rebuilds the model."""

    def _fit(self, history: pd.DataFrame, cutoff: pd.Timestamp) -> None:  # noqa: B027 - optional hook
        """Estimate from ``history`` (already truncated to week <= cutoff). Local models need nothing here."""

    @abstractmethod
    def _predict(
        self, history: pd.DataFrame, origin: pd.Timestamp, horizon: int, levels: tuple[float, ...]
    ) -> tuple[list[str], np.ndarray]:
        """Forecast every SKU in ``history`` (dense, sorted, truncated at ``origin``, each SKU ending there).

        Returns the SKUs and an array of shape (n, horizon) for point models or (n, horizon, len(levels)) for
        quantile models, aligned with the SKUs.
        """

    def _state(self) -> dict[str, JSONValue]:
        """Fitted state stored in ``model.json`` besides the parameters and cutoff."""
        return {}

    def _save_files(self, directory: Path) -> None:  # noqa: B027 - optional hook
        """Write extra artifact files (safe formats only)."""

    def _restore(self, state: Mapping[str, Any], directory: Path) -> None:  # noqa: B027 - optional hook
        """Restore the fitted state written by ``_state`` and ``_save_files``."""

    def fit(self, demand: pd.DataFrame, cutoff: pd.Timestamp) -> Self:
        cutoff = pd.Timestamp(cutoff)
        history = require_dense_panel(demand.loc[demand["week"] <= cutoff])
        if history.empty:
            raise ValueError(f"no demand at or before the cutoff {cutoff.date()}")
        self._fit(history, cutoff)
        self.cutoff = cutoff
        return self

    def predict(
        self, demand: pd.DataFrame, origin: pd.Timestamp, horizon: int, levels: Sequence[float]
    ) -> pd.DataFrame:
        origin = pd.Timestamp(origin)
        tau = check_levels(levels)
        if horizon < 1:
            raise ValueError("horizon must be at least 1")
        if self.cutoff is None:
            raise RuntimeError(f"{self.name}: fit() must be called before predict()")
        if origin < self.cutoff:
            raise ValueError(
                f"{self.name} was fitted on data up to {self.cutoff.date()}, after the origin {origin.date()}"
            )
        history = require_dense_panel(demand.loc[demand["week"] <= origin])
        if history.empty:
            raise ValueError(f"no demand at or before the origin {origin.date()}")
        last_week = history.groupby("sku", sort=False)["week"].max()
        stale = last_week.index[last_week != origin]
        if len(stale):
            raise ValueError(
                f"series of {len(stale)} SKUs end before the origin {origin.date()}: {list(stale[:5])}"
            )
        skus, values = self._predict(history, origin, horizon, tau)
        return _forecast_frame(
            self.name, skus, values, origin=origin, horizon=horizon, levels=tau, native=self.native_quantiles
        )

    def save(self, directory: Path) -> None:
        directory.mkdir(parents=True, exist_ok=True)
        document = {
            "model": self.name,
            "format": FORMAT_VERSION,
            "params": self.params(),
            "cutoff": None if self.cutoff is None else self.cutoff.isoformat(),
            "state": self._state(),
        }
        (directory / MODEL_FILE).write_text(json.dumps(document, indent=2, sort_keys=True, allow_nan=False))
        self._save_files(directory)

    @classmethod
    def load(cls, directory: Path) -> Self:
        document = read_model_document(directory)
        if document["model"] != cls.name:
            raise ValueError(f"{directory} holds a {document['model']!r} model, not {cls.name!r}")
        model = cls(**document["params"])
        model.cutoff = None if document["cutoff"] is None else pd.Timestamp(document["cutoff"])
        model._restore(document["state"], directory)
        return model


def read_model_document(directory: Path) -> dict[str, Any]:
    document: dict[str, Any] = json.loads((directory / MODEL_FILE).read_text())
    if document.get("format") != FORMAT_VERSION:
        raise ValueError(f"unsupported model format {document.get('format')!r} in {directory}")
    for key in ("model", "params", "cutoff", "state"):
        if key not in document:
            raise ValueError(f"{directory / MODEL_FILE} lacks {key!r}")
    return document


def _forecast_frame(
    model: str,
    skus: list[str],
    values: np.ndarray,
    *,
    origin: pd.Timestamp,
    horizon: int,
    levels: tuple[float, ...],
    native: bool,
) -> pd.DataFrame:
    n = len(skus)
    expected = (n, horizon, len(levels)) if native else (n, horizon)
    values = np.asarray(values, dtype=np.float64)
    if values.shape != expected:
        raise ValueError(f"{model} returned shape {values.shape}, expected {expected}")
    if not np.isfinite(values).all():
        raise ValueError(f"{model} returned non-finite forecasts")
    if not native:
        values = np.repeat(values[:, :, None], len(levels), axis=2)
    quantiles = np.maximum(np.sort(values, axis=2), 0.0).reshape(n * horizon, len(levels))
    h = np.tile(np.arange(1, horizon + 1), n)
    frame = pd.DataFrame(
        {
            "sku": np.repeat(np.asarray(skus, dtype=object), horizon).astype(str),
            "origin": np.full(n * horizon, origin.to_datetime64()).astype("datetime64[ns]"),
            "h": h.astype(np.int64),
            "week": (origin.to_datetime64() + h * np.timedelta64(7, "D")).astype("datetime64[ns]"),
            "model": model,
        }
    )
    return pd.concat([frame, pd.DataFrame(quantiles, columns=level_cols(levels))], axis=1)
