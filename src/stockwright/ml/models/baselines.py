"""Point baselines: naive, seasonal naive and moving average (PREREGISTRATION §4).

They are local, parameter-light and refit at every origin from the truncated history, so ``fit`` only records
the cutoff. Their predictive distribution comes from the calibration layer.
"""

from __future__ import annotations

from typing import ClassVar

import numpy as np
import pandas as pd

from stockwright.ml.models.base import Forecaster, JSONValue, sku_series


class NaiveForecaster(Forecaster):
    """Every horizon repeats the demand of the origin week."""

    name: ClassVar[str] = "naive"
    native_quantiles: ClassVar[bool] = False

    def params(self) -> dict[str, JSONValue]:
        return {}

    def _predict(
        self, history: pd.DataFrame, origin: pd.Timestamp, horizon: int, levels: tuple[float, ...]
    ) -> tuple[list[str], np.ndarray]:
        skus, series = sku_series(history)
        last = np.array([s[-1] for s in series], dtype=np.float64)
        return skus, np.repeat(last[:, None], horizon, axis=1)


class SeasonalNaiveForecaster(Forecaster):
    """Demand in the same week one season earlier: target ``T + h`` takes ``y[T + h - m * ceil(h / m)]``.

    Weeks before the SKU's first sale count as zero demand (the item was not sold then), which is the only
    value "the same week last year" can take for an item younger than a season. Every SKU in the
    pre-registered filter has at least 52 weeks of history, so this only matters for young items.
    """

    name: ClassVar[str] = "seasonal_naive"
    native_quantiles: ClassVar[bool] = False

    def __init__(self, season_length: int = 52) -> None:
        super().__init__()
        if season_length < 1:
            raise ValueError("season_length must be positive")
        self.season_length = season_length

    def params(self) -> dict[str, JSONValue]:
        return {"season_length": self.season_length}

    def _predict(
        self, history: pd.DataFrame, origin: pd.Timestamp, horizon: int, levels: tuple[float, ...]
    ) -> tuple[list[str], np.ndarray]:
        skus, series = sku_series(history)
        m = self.season_length
        h = np.arange(1, horizon + 1)
        back = h - m * np.ceil(h / m).astype(np.int64)  # offset from the origin, in -m+1 .. 0
        values = np.zeros((len(series), horizon), dtype=np.float64)
        for i, s in enumerate(series):
            index = s.size - 1 + back
            seen = index >= 0
            values[i, seen] = s[index[seen]]
        return skus, values


class MovingAverageForecaster(Forecaster):
    """Mean of the last ``window`` weeks (or of all weeks since the first sale when there are fewer).

    With ``window=8`` this is also the demand estimate of the merchant's cover-N-weeks rule.
    """

    name: ClassVar[str] = "moving_average"
    native_quantiles: ClassVar[bool] = False

    def __init__(self, window: int = 8) -> None:
        super().__init__()
        if window < 1:
            raise ValueError("window must be positive")
        self.window = window

    def params(self) -> dict[str, JSONValue]:
        return {"window": self.window}

    def _predict(
        self, history: pd.DataFrame, origin: pd.Timestamp, horizon: int, levels: tuple[float, ...]
    ) -> tuple[list[str], np.ndarray]:
        skus, series = sku_series(history)
        mean = np.array([s[-self.window :].mean() for s in series], dtype=np.float64)
        return skus, np.repeat(mean[:, None], horizon, axis=1)
