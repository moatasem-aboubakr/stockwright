"""Leakage-safe features for the global LightGBM model (PREREGISTRATION §4, §4.1; ARCHITECTURE §3.4).

A row describes one (sku, origin, h): it forecasts the target week ``origin + h`` from data observed at or
before ``origin``. Every public function first truncates the Demand frame to ``week <= origin`` (or
``<= cutoff`` for training rows), so post-origin data cannot reach a feature even if a caller passes the full
panel.

Features (computed per SKU from its series, which starts at its first sale week):

- ``h``;
- ``lag_1`` ... ``lag_8``: demand in the origin week and the seven weeks before it;
- ``mean_w``, ``std_w`` (sample, ddof=1), ``max_w`` over the last w = 4, 8, 26, 52 weeks ending at the origin,
  over the weeks available when the series is shorter than w;
- ``zero_share_26``: share of zero-demand weeks among the last 26;
- ``weeks_since_sale``: weeks from the last positive week to the origin (0 if the origin week sold);
- ``seasonal_52``: demand 52 weeks before the target week, and ``seasonal_52_nbhd`` the mean over that week
  and its two neighbours; both lie at or before the origin because h <= 51;
- ``week_of_year`` (ISO) of the target week, ``closed`` (the target week is a projected closure week, see
  :func:`closure_flags`) and ``weeks_to_christmas`` (weeks from the target week to the week containing
  25 December);
- ``price_ratio``: last known unit price over the median weekly price of the last 26 weeks (NaN when no price
  was seen in that window); the future price is never used;
- ``log_scale``: natural log of the target scale;
- ``cls``: Syntetos-Boylan class at the origin as an integer code (index in ``DEMAND_CLASSES``), to be
  declared categorical.

Values that need weeks before the SKU's first sale (early lags, early seasonal values) are NaN, which LightGBM
treats as missing. The target scale is the mean demand over the last 26 weeks at the origin; when that mean is
zero (no sale in 26 weeks) it falls back to the mean over the SKU's whole history, which is positive because
every series starts with a sale. The training target is ``y / target_scale``.
"""

from __future__ import annotations

from collections.abc import Iterable
from typing import Any, Final

import numpy as np
import pandas as pd
from pandas.core.groupby import SeriesGroupBy

from stockwright.ml.constants import DEMAND_CLASSES, DEMAND_COLUMNS
from stockwright.ml.data.classify import classify

WINDOWS: Final[tuple[int, ...]] = (4, 8, 26, 52)
N_LAGS: Final[int] = 8
SEASON: Final[int] = 52
SCALE_WINDOW: Final[int] = 26
MAX_HORIZON: Final[int] = SEASON - 1  # seasonal_52_nbhd reads target - 51, which must be <= origin

FEATURE_COLUMNS: Final[tuple[str, ...]] = (
    "h",
    *(f"lag_{k}" for k in range(1, N_LAGS + 1)),
    *(f"{stat}_{w}" for w in WINDOWS for stat in ("mean", "std", "max")),
    "zero_share_26",
    "weeks_since_sale",
    "seasonal_52",
    "seasonal_52_nbhd",
    "week_of_year",
    "closed",
    "weeks_to_christmas",
    "price_ratio",
    "log_scale",
    "cls",
)
CATEGORICAL_FEATURES: Final[tuple[str, ...]] = ("cls",)
KEY_COLUMNS: Final[tuple[str, ...]] = ("sku", "origin", "week")  # plus "h", which is also a feature

_WEEK: Final[np.timedelta64] = np.timedelta64(7, "D").astype("timedelta64[ns]")
_CLASS_CODE: Final[dict[str, float]] = {name: float(i) for i, name in enumerate(DEMAND_CLASSES)}


def require_dense_panel(demand: pd.DataFrame) -> pd.DataFrame:
    """Validate the Demand invariants the feature maths relies on; return a copy sorted by (sku, week).

    Each SKU must have exactly one row per consecutive Monday from its first week to its last, so that a row
    offset equals a week offset, and ``y`` must be finite and non-negative. Raises ``ValueError`` otherwise.
    ``week`` is returned as ``datetime64[ns]`` whatever resolution the caller used.
    """
    missing = [c for c in DEMAND_COLUMNS if c not in demand.columns]
    if missing:
        raise ValueError(f"demand is missing columns {missing}")
    frame = demand.sort_values(["sku", "week"], kind="stable").reset_index(drop=True)
    frame["week"] = frame["week"].astype("datetime64[ns]")
    if frame.empty:
        return frame
    week = pd.DatetimeIndex(frame["week"])
    if not ((week == week.normalize()) & (week.day_of_week == 0)).all():
        raise ValueError("demand weeks must be Mondays at midnight")
    y = frame["y"].to_numpy(dtype=np.float64)
    if not np.isfinite(y).all() or (y < 0).any():
        raise ValueError("demand y must be finite and non-negative")
    sku = frame["sku"].to_numpy()
    steps = np.diff(week.asi8)[sku[1:] == sku[:-1]]
    if (steps != _WEEK.astype(np.int64)).any():
        raise ValueError("each SKU's weeks must be unique and consecutive (zero-filled panel)")
    return frame


def _rolling(grouped: SeriesGroupBy[Any, Any], window: int, stat: str) -> np.ndarray:
    # The frame is sorted by sku and grouped with sort=False, so the group-wise result is in row order.
    values = getattr(grouped.rolling(window, min_periods=1), stat)()
    return np.asarray(values.to_numpy(dtype=np.float64))


def _origin_features(frame: pd.DataFrame) -> pd.DataFrame:
    """Features that depend only on (sku, origin), for every row of a dense, sorted frame.

    Each row is treated as an origin; every statistic uses that row and earlier rows of the same SKU.
    """
    out = pd.DataFrame({"sku": frame["sku"].astype(str), "week": frame["week"]})
    y = frame.groupby("sku", sort=False)["y"]
    for k in range(1, N_LAGS + 1):
        out[f"lag_{k}"] = y.shift(k - 1).to_numpy(dtype=np.float64)
    for w in WINDOWS:
        out[f"mean_{w}"] = _rolling(y, w, "mean")
        out[f"std_{w}"] = _rolling(y, w, "std")
        out[f"max_{w}"] = _rolling(y, w, "max")
    out["zero_share_26"] = _rolling(
        (frame["y"] == 0).astype(np.float64).groupby(frame["sku"], sort=False), 26, "mean"
    )

    position = frame.groupby("sku", sort=False).cumcount().to_numpy(dtype=np.float64)
    sale_position = pd.Series(np.where(frame["y"].to_numpy() > 0, position, np.nan))
    last_sale = sale_position.groupby(frame["sku"].to_numpy(), sort=False).ffill()
    out["weeks_since_sale"] = position - last_sale.to_numpy(dtype=np.float64)

    price = frame.groupby("sku", sort=False)["price"]
    last_price = price.ffill().to_numpy(dtype=np.float64)
    median_price = _rolling(price, 26, "median")
    with np.errstate(divide="ignore", invalid="ignore"):
        out["price_ratio"] = np.where(median_price > 0, last_price / median_price, np.nan)

    recent_mean = _rolling(y, SCALE_WINDOW, "mean")
    history_mean = y.expanding().mean().to_numpy(dtype=np.float64)
    scale = np.where(recent_mean > 0, recent_mean, history_mean)
    out["target_scale"] = scale
    out["log_scale"] = np.log(scale)
    return out


def _class_codes(frame: pd.DataFrame, origins: Iterable[pd.Timestamp]) -> pd.DataFrame:
    """Syntetos-Boylan class code per (sku, origin), computed by ``classify`` itself at each origin."""
    pieces = []
    for value in origins:
        origin = pd.Timestamp(value)
        classes = classify(frame, origin)
        pieces.append(
            pd.DataFrame({"sku": classes.index.astype(str), "week": origin, "cls": classes.map(_CLASS_CODE)})
        )
    codes = pd.concat(pieces, ignore_index=True)
    codes["week"] = codes["week"].astype("datetime64[ns]")
    codes["cls"] = codes["cls"].astype(np.float64)
    return codes


def _anchor_weeks(years: np.ndarray, month: int, day: int) -> np.ndarray:
    """Monday starting the week that contains ``day``/``month`` of each year."""
    dates = pd.to_datetime(pd.DataFrame({"year": years, "month": month, "day": day}))
    return (dates - pd.to_timedelta(dates.dt.day_of_week, unit="D")).to_numpy(dtype="datetime64[ns]")


def _new_year_offset(weeks: np.ndarray) -> np.ndarray:
    """Signed weeks from each week to the nearest week containing 1 January (that week has offset 0)."""
    stamps = np.asarray(weeks, dtype="datetime64[ns]")
    years = pd.DatetimeIndex(stamps).year.to_numpy()
    this_year = (stamps - _anchor_weeks(years, 1, 1)) // _WEEK
    next_year = (stamps - _anchor_weeks(years + 1, 1, 1)) // _WEEK
    return np.asarray(np.where(np.abs(next_year) < np.abs(this_year), next_year, this_year), dtype=np.int64)


def closure_flags(
    closed_weeks: Iterable[pd.Timestamp], targets: np.ndarray, origins: np.ndarray
) -> np.ndarray:
    """Projected closure flag of each target week, as known at its origin.

    Closures are treated as an annual calendar anchored on New Year: a closed week ``k`` weeks from the week
    containing 1 January marks the week at offset ``k`` in every later year as closed. A target is flagged
    only when such a closure was observed at or before its origin, so the flag is known in advance without
    reading post-origin rows. (Online Retail II closes in the week containing 1 January.)
    """
    closed = np.array(sorted({pd.Timestamp(w) for w in closed_weeks}), dtype="datetime64[ns]")
    flags = np.zeros(len(targets), dtype=bool)
    if closed.size == 0:
        return flags
    first_seen: dict[int, np.datetime64] = {}
    for offset, week in zip(_new_year_offset(closed), closed, strict=True):
        first_seen.setdefault(int(offset), week)
    target_offset = _new_year_offset(np.asarray(targets, dtype="datetime64[ns]"))
    origin_values = np.asarray(origins, dtype="datetime64[ns]")
    for offset, week in first_seen.items():
        flags |= (target_offset == offset) & (week <= origin_values)
    return flags


def _weeks_to_christmas(targets: np.ndarray) -> np.ndarray:
    stamps = np.asarray(targets, dtype="datetime64[ns]")
    years = pd.DatetimeIndex(stamps).year.to_numpy()
    this_year = (_anchor_weeks(years, 12, 25) - stamps) // _WEEK
    next_year = (_anchor_weeks(years + 1, 12, 25) - stamps) // _WEEK
    return np.asarray(np.where(this_year >= 0, this_year, next_year), dtype=np.float64)


def _check_horizon(horizon: int) -> None:
    if not 1 <= horizon <= MAX_HORIZON:
        raise ValueError(f"horizon must be in 1..{MAX_HORIZON}")


def _rows(frame: pd.DataFrame, base: pd.DataFrame, keep: np.ndarray, horizon: int) -> pd.DataFrame:
    """Cross the origin rows selected by ``keep`` with h = 1..horizon and add the target-week columns.

    Shifts run over the whole (truncated) frame, so ``seasonal_52`` and the actual ``y`` of the target week
    come from the SKU's own series; ``y`` is NaN when the target week is beyond the frame.
    """
    y = frame.groupby("sku", sort=False)["y"]
    closed_weeks = frame.loc[frame["closed"].astype(bool), "week"].unique()
    origins = base.loc[keep, "week"].to_numpy(dtype="datetime64[ns]")
    pieces = []
    for h in range(1, horizon + 1):
        piece = base.loc[keep].rename(columns={"week": "origin"})
        target = origins + h * _WEEK
        piece["h"] = h
        piece["week"] = target
        piece["seasonal_52"] = y.shift(SEASON - h).to_numpy(dtype=np.float64)[keep]
        neighbours = np.column_stack(
            [y.shift(SEASON - h + d).to_numpy(dtype=np.float64)[keep] for d in (-1, 0, 1)]
        )
        counts = np.isfinite(neighbours).sum(axis=1)
        piece["seasonal_52_nbhd"] = np.where(
            counts > 0, np.nansum(neighbours, axis=1) / np.maximum(counts, 1), np.nan
        )
        piece["week_of_year"] = pd.DatetimeIndex(target).isocalendar().week.to_numpy(dtype=np.float64)
        piece["closed"] = closure_flags(closed_weeks, target, origins).astype(np.float64)
        piece["weeks_to_christmas"] = _weeks_to_christmas(target)
        piece["y"] = y.shift(-h).to_numpy(dtype=np.float64)[keep]
        pieces.append(piece)
    rows = pd.concat(pieces, ignore_index=True)
    rows["origin"] = rows["origin"].astype("datetime64[ns]")
    rows["week"] = rows["week"].astype("datetime64[ns]")
    return rows.sort_values(["origin", "sku", "h"], kind="stable").reset_index(drop=True)


def training_rows(demand: pd.DataFrame, cutoff: pd.Timestamp, horizon: int) -> pd.DataFrame:
    """Every (sku, origin, h) whose target week ``origin + h`` is at or before ``cutoff``.

    Columns: ``sku, origin, week`` (target week), the ``FEATURE_COLUMNS`` (``h`` first), ``target_scale``,
    ``y`` (demand in the target week) and ``target`` (= y / target_scale). Only rows with ``week <= cutoff``
    are read, and the features of each row only use weeks at or before its own origin.
    """
    _check_horizon(horizon)
    frame = require_dense_panel(demand.loc[demand["week"] <= pd.Timestamp(cutoff)])
    columns = [*KEY_COLUMNS, *FEATURE_COLUMNS, "target_scale", "y", "target"]
    if frame.empty:
        return pd.DataFrame(columns=columns)
    base = _origin_features(frame)
    codes = _class_codes(frame, base["week"].unique())
    base = base.merge(codes, on=["sku", "week"], how="left", validate="one_to_one")
    rows = _rows(frame, base, np.ones(len(base), dtype=bool), horizon)
    rows = rows.loc[rows["y"].notna()].reset_index(drop=True)
    rows["target"] = rows["y"] / rows["target_scale"]
    return rows.loc[:, columns]


def prediction_rows(demand: pd.DataFrame, origin: pd.Timestamp, horizon: int) -> pd.DataFrame:
    """Feature rows for every SKU observed at ``origin`` and h = 1..horizon; reads only weeks <= origin.

    Columns: ``sku, origin, week`` (target week), the ``FEATURE_COLUMNS`` (``h`` first) and ``target_scale``.
    SKUs with no row at ``origin`` (first sale after it, or a series that ended earlier) get no rows.
    """
    _check_horizon(horizon)
    origin = pd.Timestamp(origin)
    frame = require_dense_panel(demand.loc[demand["week"] <= origin])
    columns = [*KEY_COLUMNS, *FEATURE_COLUMNS, "target_scale"]
    keep = (frame["week"] == origin).to_numpy()
    if not keep.any():
        return pd.DataFrame(columns=columns)
    base = _origin_features(frame)
    codes = _class_codes(frame, [origin])
    base = base.merge(codes, on=["sku", "week"], how="left", validate="one_to_one")
    rows = _rows(frame, base, keep, horizon)
    return rows.loc[:, columns]
