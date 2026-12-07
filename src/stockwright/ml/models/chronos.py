"""Zero-shot foundation models: Chronos-2 and Chronos-Bolt (PREREGISTRATION §4; ARCHITECTURE §3.4, §7).

Both run through the ``chronos-forecasting`` pipelines (``BaseChronosPipeline.from_pretrained``) and are
never trained on tenant data, so ``fit`` only loads the weights (which surfaces a missing ``tsfm`` extra or
missing weights as :class:`ModelUnavailable` before any forecast is attempted).

- Weights come from a local directory or the local Hugging Face cache only: ``HF_HUB_OFFLINE=1`` is set,
  ``local_files_only=True`` and ``use_safetensors=True`` are passed. ``model_path`` is either a directory
  holding ``config.json`` and ``model.safetensors`` or a Hub repo id resolved in the cache (``cache_dir``
  overrides the cache location).
- Context is each SKU's full history at the origin (every week since its first sale); the models' own context
  limits (2,048 steps for Bolt, 8,192 for Chronos-2) are far beyond a weekly panel. Series are forecast in
  batches of ``batch_size`` and the pipelines left-pad shorter series internally.
- The models emit quantiles at their own training levels (Chronos-Bolt 0.1 ... 0.9; Chronos-2 0.01, 0.05,
  0.1 ... 0.9, 0.95, 0.99). :func:`interpolate_quantiles` maps them to the requested levels.
- torch is imported lazily and the device is ``cpu`` unless configured (any ``torch.device`` string).
"""

from __future__ import annotations

import os
from abc import abstractmethod
from collections.abc import Sequence
from pathlib import Path
from typing import Any, ClassVar, Final

import numpy as np
import pandas as pd
from scipy.special import ndtri

from stockwright.ml.models.base import Forecaster, JSONValue, ModelUnavailable, sku_series

WEIGHTS_FILE: Final[str] = "model.safetensors"


def interpolate_quantiles(
    native_levels: Sequence[float], native_values: np.ndarray, levels: Sequence[float]
) -> np.ndarray:
    """Map quantiles at ``native_levels`` (last axis of ``native_values``) to ``levels``.

    The quantile function is interpolated linearly in the normal-score scale z = Φ⁻¹(τ) and extended beyond
    the outermost native levels along the slope of the outermost segment. The map is exact when the predictive
    distribution is any normal (its quantile function is linear in z), monotone in τ because the native values
    are sorted first and every segment slope is then non-negative, and it extrapolates the tails instead of
    flattening them at the outer native quantile (Chronos-Bolt has no level outside [0.1, 0.9]). The result
    can be negative in the lower tail; the forecaster clips at zero afterwards.
    """
    tau = np.asarray(native_levels, dtype=np.float64)
    if tau.ndim != 1 or tau.size < 2 or np.any(np.diff(tau) <= 0) or tau[0] <= 0 or tau[-1] >= 1:
        raise ValueError("native levels must be at least two strictly increasing values in (0, 1)")
    values = np.sort(np.asarray(native_values, dtype=np.float64), axis=-1)
    if values.shape[-1] != tau.size:
        raise ValueError(f"the last axis must hold {tau.size} native quantiles, got {values.shape[-1]}")
    z_native = ndtri(tau)
    z = ndtri(np.asarray(levels, dtype=np.float64))
    segment = np.clip(np.searchsorted(z_native, z, side="right") - 1, 0, tau.size - 2)
    weight = (z - z_native[segment]) / (z_native[segment + 1] - z_native[segment])
    lower = values[..., segment]
    upper = values[..., segment + 1]
    return np.asarray(lower + weight * (upper - lower), dtype=np.float64)


class _ChronosForecaster(Forecaster):
    native_quantiles: ClassVar[bool] = True
    default_model_path: ClassVar[str]
    pipeline_class: ClassVar[str]

    def __init__(
        self,
        *,
        model_path: str | None = None,
        device: str = "cpu",
        batch_size: int = 64,
        cache_dir: str | None = None,
        weights_revision: str | None = None,
    ) -> None:
        super().__init__()
        if batch_size < 1:
            raise ValueError("batch_size must be positive")
        self.model_path = model_path or self.default_model_path
        self.device = device
        self.batch_size = batch_size
        self.cache_dir = cache_dir
        self.weights_revision = weights_revision
        self._pipeline: Any = None

    def params(self) -> dict[str, JSONValue]:
        return {
            "model_path": self.model_path,
            "device": self.device,
            "batch_size": self.batch_size,
            "cache_dir": self.cache_dir,
            "weights_revision": self.weights_revision,
        }

    def _weights_directory(self) -> Path:
        local = Path(self.model_path).expanduser()
        # Hub repo ids look like "owner/name"; anything absolute or explicitly relative is a directory.
        if local.is_absolute() or self.model_path.startswith((".", "~")) or local.is_dir():
            if not local.is_dir():
                raise ModelUnavailable(f"{self.name}: weights directory {local} does not exist")
            directory = local
        else:
            try:
                from huggingface_hub import snapshot_download  # noqa: PLC0415 - optional tsfm extra
            except ImportError as exc:
                raise ModelUnavailable(f"{self.name}: the tsfm extra is not installed ({exc})") from exc
            try:
                # B615 (unpinned Hub download) does not apply: local_files_only=True only resolves the local
                # cache and never contacts the Hub; when a weights revision is given it is checked against the
                # resolved snapshot directory below.
                repo, cache = self.model_path, self.cache_dir
                cached = snapshot_download(repo, local_files_only=True, cache_dir=cache)  # nosec B615
                directory = Path(cached)
            except OSError as exc:  # huggingface_hub's LocalEntryNotFoundError is an OSError
                raise ModelUnavailable(
                    f"{self.name}: no cached weights for {self.model_path!r} ({exc})"
                ) from exc
        for required in ("config.json", WEIGHTS_FILE):
            if not (directory / required).is_file():
                raise ModelUnavailable(f"{self.name}: {directory} has no {required}")
        if self.weights_revision is not None and directory.name != self.weights_revision:
            raise ModelUnavailable(
                f"{self.name}: weights revision {self.weights_revision!r} requested, found {directory.name!r}"
            )
        return directory

    def _load_pipeline(self) -> Any:
        if self._pipeline is not None:
            return self._pipeline
        os.environ["HF_HUB_OFFLINE"] = "1"
        directory = self._weights_directory()
        try:
            import torch  # noqa: PLC0415 - optional tsfm extra
            from chronos import BaseChronosPipeline  # noqa: PLC0415 - optional tsfm extra
        except ImportError as exc:
            raise ModelUnavailable(f"{self.name}: the tsfm extra is not installed ({exc})") from exc
        pipeline = BaseChronosPipeline.from_pretrained(
            str(directory), local_files_only=True, use_safetensors=True
        )
        if type(pipeline).__name__ != self.pipeline_class:
            raise ValueError(
                f"{self.name} expects a {self.pipeline_class}; {directory} holds a {type(pipeline).__name__}"
            )
        pipeline.model.to(torch.device(self.device))
        pipeline.model.eval()
        self.weights_revision = directory.name
        self._pipeline = pipeline
        return pipeline

    def _fit(self, history: pd.DataFrame, cutoff: pd.Timestamp) -> None:
        self._load_pipeline()

    def _predict(
        self, history: pd.DataFrame, origin: pd.Timestamp, horizon: int, levels: tuple[float, ...]
    ) -> tuple[list[str], np.ndarray]:
        pipeline = self._load_pipeline()  # raises ModelUnavailable before torch is touched if it is missing
        import torch  # noqa: PLC0415 - optional tsfm extra

        skus, series = sku_series(history)
        native = []
        with torch.inference_mode():
            for start in range(0, len(series), self.batch_size):
                context = [
                    torch.tensor(s, dtype=torch.float32) for s in series[start : start + self.batch_size]
                ]
                native.append(self._native_quantiles(pipeline, context, horizon))
        values = np.concatenate(native, axis=0).swapaxes(1, 2)  # (n, horizon, native levels)
        return skus, interpolate_quantiles(pipeline.quantiles, values, levels)

    @abstractmethod
    def _native_quantiles(self, pipeline: Any, context: list[Any], horizon: int) -> np.ndarray:
        """Native quantile forecasts of shape (len(context), native levels, horizon)."""


class Chronos2Forecaster(_ChronosForecaster):
    """Chronos-2 (Ansari et al., 2025, arXiv:2510.15821), univariate zero-shot."""

    name: ClassVar[str] = "chronos2"
    default_model_path: ClassVar[str] = "amazon/chronos-2"
    pipeline_class: ClassVar[str] = "Chronos2Pipeline"

    def _native_quantiles(self, pipeline: Any, context: list[Any], horizon: int) -> np.ndarray:
        # One tensor of shape (n_variates=1, native levels, horizon) per series.
        out = pipeline.predict(context, prediction_length=horizon, batch_size=self.batch_size)
        return np.stack([tensor[0].cpu().numpy() for tensor in out])


class ChronosBoltSmallForecaster(_ChronosForecaster):
    """Chronos-Bolt small (amazon/chronos-bolt-small), the patch-based successor of Chronos (Ansari et al.,
    2024, TMLR), zero-shot."""

    name: ClassVar[str] = "chronos_bolt_small"
    default_model_path: ClassVar[str] = "amazon/chronos-bolt-small"
    pipeline_class: ClassVar[str] = "ChronosBoltPipeline"

    def _native_quantiles(self, pipeline: Any, context: list[Any], horizon: int) -> np.ndarray:
        # One tensor of shape (batch, native levels, horizon).
        return np.asarray(pipeline.predict(context, prediction_length=horizon).cpu().numpy())
