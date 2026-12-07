"""Local statistical models via statsforecast: Croston-SBA, TSB, non-seasonal AutoETS (PREREGISTRATION §4).

Each model is refit at every origin on the truncated history of every SKU, in one batched ``StatsForecast``
call with ``n_jobs=1`` (the parallelism belongs to the caller). They are point models: statsforecast's mean
forecast fills every quantile and the calibration layer supplies the distribution. statsforecast is imported
on first use because its import is slow and most callers of this package do not need it.

References: Syntetos & Boylan (2005), "The accuracy of intermittent demand estimates", IJF 21(2):303-314;
Teunter, Syntetos & Babai (2011), "Intermittent demand: linking forecasting to inventory obsolescence", EJOR
214(3):606-615; Hyndman et al. (2002), "A state space framework for automatic forecasting using exponential
smoothing methods", IJF 18(3):439-454.
"""

from __future__ import annotations

from abc import abstractmethod
from typing import Any, ClassVar, Final

import numpy as np
import pandas as pd

from stockwright.ml.models.base import Forecaster, JSONValue, sku_series

# AutoETS needs more observations than parameters for its information criteria; with fewer than eight weekly
# values statsforecast's model search finds no admissible ETS model (checked on statsforecast 2.0.1).
ETS_MIN_OBSERVATIONS: Final[int] = 8


def _statsforecast_mean(model: Any, skus: list[str], series: list[np.ndarray], horizon: int) -> np.ndarray:
    """Mean forecasts of shape (len(skus), horizon) from one batched StatsForecast call."""
    from statsforecast import StatsForecast  # noqa: PLC0415 - slow import, deferred to first use

    if not skus:
        return np.zeros((0, horizon), dtype=np.float64)
    lengths = np.array([s.size for s in series])
    # A synthetic integer time index is enough: the models are non-seasonal and only the order matters.
    frame = pd.DataFrame(
        {
            "unique_id": np.repeat(np.arange(len(skus)), lengths),
            "ds": np.concatenate([np.arange(n) for n in lengths]),
            "y": np.concatenate(series),
        }
    )
    result = StatsForecast(models=[model], freq=1, n_jobs=1).forecast(df=frame, h=horizon)
    result = result.sort_values(["unique_id", "ds"], kind="stable")
    values = np.asarray(result[model.alias].to_numpy(dtype=np.float64)).reshape(len(skus), horizon)
    order = result["unique_id"].to_numpy().reshape(len(skus), horizon)[:, 0]
    if not np.array_equal(order, np.arange(len(skus))):
        raise RuntimeError("statsforecast returned an unexpected set of series")
    return values


class _StatsForecastModel(Forecaster):
    native_quantiles: ClassVar[bool] = False

    @abstractmethod
    def _model(self) -> Any:
        """A fresh statsforecast model instance."""

    def _predict(
        self, history: pd.DataFrame, origin: pd.Timestamp, horizon: int, levels: tuple[float, ...]
    ) -> tuple[list[str], np.ndarray]:
        skus, series = sku_series(history)
        return skus, _statsforecast_mean(self._model(), skus, series, horizon)


class CrostonSBAForecaster(_StatsForecastModel):
    """Croston's method with the Syntetos-Boylan bias correction (statsforecast ``CrostonSBA``)."""

    name: ClassVar[str] = "croston_sba"

    def params(self) -> dict[str, JSONValue]:
        return {}

    def _model(self) -> Any:
        from statsforecast.models import CrostonSBA  # noqa: PLC0415 - slow import

        return CrostonSBA()


class TSBForecaster(_StatsForecastModel):
    """Teunter-Syntetos-Babai: smoothed demand probability times smoothed demand size."""

    name: ClassVar[str] = "tsb"

    def __init__(self, alpha_d: float = 0.1, alpha_p: float = 0.1) -> None:
        super().__init__()
        if not (0 < alpha_d <= 1 and 0 < alpha_p <= 1):
            raise ValueError("TSB smoothing parameters must be in (0, 1]")
        self.alpha_d = alpha_d
        self.alpha_p = alpha_p

    def params(self) -> dict[str, JSONValue]:
        return {"alpha_d": self.alpha_d, "alpha_p": self.alpha_p}

    def _model(self) -> Any:
        from statsforecast.models import TSB  # noqa: PLC0415 - slow import

        return TSB(alpha_d=self.alpha_d, alpha_p=self.alpha_p)


class ETSForecaster(_StatsForecastModel):
    """Non-seasonal AutoETS (``model="ZZN"``, season length 1), selected by AICc per SKU.

    No ETS model is identifiable from fewer than ``ETS_MIN_OBSERVATIONS`` weeks, so SKUs with a shorter
    history (new items in the product; none in the pre-registered filter) are forecast by their history mean.
    """

    name: ClassVar[str] = "ets"

    def params(self) -> dict[str, JSONValue]:
        return {}

    def _model(self) -> Any:
        from statsforecast.models import AutoETS  # noqa: PLC0415 - slow import

        return AutoETS(model="ZZN", season_length=1)

    def _predict(
        self, history: pd.DataFrame, origin: pd.Timestamp, horizon: int, levels: tuple[float, ...]
    ) -> tuple[list[str], np.ndarray]:
        skus, series = sku_series(history)
        long = np.array([s.size >= ETS_MIN_OBSERVATIONS for s in series], dtype=bool)
        values = np.empty((len(skus), horizon), dtype=np.float64)
        short_mean = [s.mean() for s, ok in zip(series, long, strict=True) if not ok]
        values[~long] = np.asarray(short_mean, dtype=np.float64)[:, None]
        values[long] = _statsforecast_mean(
            self._model(),
            [sku for sku, ok in zip(skus, long, strict=True) if ok],
            [s for s, ok in zip(series, long, strict=True) if ok],
            horizon,
        )
        return skus, values
