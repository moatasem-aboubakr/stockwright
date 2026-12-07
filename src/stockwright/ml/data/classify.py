"""Syntetos-Boylan demand classification and the pre-registered SKU filter (PREREGISTRATION §2.2).

Syntetos, Boylan & Croston (2005), "On the categorization of demand patterns", JORS 56(5):495-503. With ADI
the average inter-demand interval (periods per period with positive demand) and CV² the squared coefficient of
variation of the positive demand sizes (population variance):

    smooth        ADI < 1.32 and CV² < 0.49
    erratic       ADI < 1.32 and CV² >= 0.49
    intermittent  ADI >= 1.32 and CV² < 0.49
    lumpy         ADI >= 1.32 and CV² >= 0.49

Every week of the series up to the cutoff counts, closure weeks included: the pre-registration does not
exclude them.
"""

from __future__ import annotations

from typing import Final, Literal, cast

import numpy as np
import pandas as pd

ADI_CUTOFF: Final[float] = 1.32
CV2_CUTOFF: Final[float] = 0.49

DemandClass = Literal["smooth", "erratic", "intermittent", "lumpy"]


def _classes(adi: np.ndarray, cv2: np.ndarray) -> np.ndarray:
    frequent = adi < ADI_CUTOFF
    stable = cv2 < CV2_CUTOFF
    return np.select(
        [frequent & stable, frequent & ~stable, ~frequent & stable],
        ["smooth", "erratic", "intermittent"],
        default="lumpy",
    )


def sb_class(y: np.ndarray) -> DemandClass:
    """Class of one demand series (all periods count; at least one must be positive)."""
    values = np.asarray(y, dtype=np.float64)
    if values.ndim != 1 or not np.isfinite(values).all() or (values < 0).any():
        raise ValueError("y must be a 1-d array of finite, non-negative values")
    sizes = values[values > 0]
    if sizes.size == 0:
        raise ValueError("the Syntetos-Boylan class is undefined for a series without positive demand")
    adi = values.size / sizes.size
    cv2 = float(np.var(sizes) / np.mean(sizes) ** 2)
    return cast(DemandClass, str(_classes(np.array([adi]), np.array([cv2]))[0]))


def classify(demand: pd.DataFrame, cutoff: pd.Timestamp) -> pd.Series:
    """Class per SKU from the weeks up to and including ``cutoff``.

    SKUs without positive demand by the cutoff have no class and are absent from the result.
    """
    window = demand.loc[demand["week"] <= cutoff, ["sku", "y"]]
    positive = window.loc[window["y"] > 0]
    sizes = positive.groupby("sku")["y"]
    stats = pd.DataFrame(
        {
            "periods": window.groupby("sku").size(),
            "nonzero": sizes.size(),
            "mean": sizes.mean(),
            "var": sizes.var(ddof=0),
        }
    ).dropna(subset=["nonzero"])
    adi = (stats["periods"] / stats["nonzero"]).to_numpy(dtype=np.float64)
    cv2 = (stats["var"] / stats["mean"] ** 2).to_numpy(dtype=np.float64)
    return pd.Series(_classes(adi, cv2), index=stats.index.astype(str), name="cls").rename_axis("sku")


def sku_filter(
    demand: pd.DataFrame, cutoff: pd.Timestamp, min_history_weeks: int = 52, min_nonzero_weeks: int = 12
) -> list[str]:
    """SKUs whose first sale is at least ``min_history_weeks`` before ``cutoff`` and that have at least
    ``min_nonzero_weeks`` weeks of positive demand up to and including ``cutoff``; sorted."""
    window = demand.loc[demand["week"] <= cutoff]
    first_sale = window.loc[window["y"] > 0].groupby("sku")["week"].min()
    nonzero = window.loc[window["y"] > 0].groupby("sku").size()
    eligible = (first_sale <= cutoff - pd.Timedelta(weeks=min_history_weeks)) & (nonzero >= min_nonzero_weeks)
    return sorted(str(sku) for sku in eligible.index[eligible])
