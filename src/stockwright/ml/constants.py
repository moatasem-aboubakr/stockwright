"""Shared constants and frame helpers for the ML library (see docs/architecture/ARCHITECTURE.md §3)."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Final

import numpy as np
import pandas as pd

LEVELS: Final[tuple[float, ...]] = (
    0.01,
    0.025,
    0.05,
    0.1,
    0.2,
    0.3,
    0.4,
    0.5,
    0.6,
    0.7,
    0.8,
    0.9,
    0.95,
    0.975,
    0.99,
)
SQL_LEVELS: Final[tuple[float, ...]] = (0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9)
INTERVALS: Final[dict[int, tuple[float, float]]] = {
    80: (0.1, 0.9),
    90: (0.05, 0.95),
    95: (0.025, 0.975),
    98: (0.01, 0.99),
}
HORIZON: Final[int] = 8
SEED: Final[int] = 20261207
DEMAND_CLASSES: Final[tuple[str, ...]] = ("smooth", "erratic", "intermittent", "lumpy")

FORECAST_KEY_COLUMNS: Final[tuple[str, ...]] = ("sku", "origin", "h", "week", "model")
DEMAND_COLUMNS: Final[tuple[str, ...]] = ("sku", "week", "y", "price", "closed")


def level_col(level: float) -> str:
    """Column name holding the forecast quantile at ``level`` (e.g. 0.025 -> "q0.025")."""
    return f"q{level:g}"


def level_cols(levels: Sequence[float] = LEVELS) -> list[str]:
    return [level_col(q) for q in levels]


def quantile_matrix(frame: pd.DataFrame, levels: Sequence[float] = LEVELS) -> np.ndarray:
    """Return the quantile columns of a Forecast frame as a float64 array of shape (n, len(levels))."""
    return frame[level_cols(levels)].to_numpy(dtype=np.float64)


def week_floor(values: pd.Series | pd.DatetimeIndex) -> pd.Series | pd.DatetimeIndex:
    """Map timestamps to the Monday (00:00) that starts their ISO week."""
    stamps = pd.to_datetime(values)
    if isinstance(stamps, pd.Series):
        return stamps.dt.to_period("W-SUN").dt.start_time.astype("datetime64[ns]")
    return pd.DatetimeIndex(stamps.to_period("W-SUN").start_time.astype("datetime64[ns]"))
