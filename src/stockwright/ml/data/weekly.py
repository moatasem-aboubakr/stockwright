"""Weekly demand panel from order lines (ARCHITECTURE §3.2 ``Demand``; PREREGISTRATION §2.1 rules 6-8)."""

from __future__ import annotations

from collections.abc import Collection

import numpy as np
import pandas as pd

from stockwright.ml.constants import DEMAND_COLUMNS, week_floor

_WEEK_NS = np.int64(pd.Timedelta(weeks=1).value)


def _is_week_start(stamp: pd.Timestamp) -> bool:
    return stamp == stamp.normalize() and stamp.day_of_week == 0


def empty_demand() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "sku": pd.Series(dtype=str),
            "week": pd.Series(dtype="datetime64[ns]"),
            "y": pd.Series(dtype=np.float64),
            "price": pd.Series(dtype=np.float64),
            "closed": pd.Series(dtype=bool),
        }
    )


def to_weekly(
    lines: pd.DataFrame,
    *,
    panel_end: pd.Timestamp | None = None,
    closures: Collection[pd.Timestamp] = frozenset(),
) -> pd.DataFrame:
    """Aggregate OrderLines to one row per (sku, Monday week) from the SKU's first sale to ``panel_end``.

    ``y`` is the summed quantity (large orders included), ``price`` the mean unit price of the week's lines
    (NaN in weeks without a sale), gaps are zero-filled and ``closed`` marks the given closure weeks. Lines
    after the week starting at ``panel_end`` are outside the panel and ignored; ``panel_end`` defaults to the
    last week with a line. SKUs whose first sale is after ``panel_end`` do not appear.
    """
    if (lines["quantity"] <= 0).any() or not np.isfinite(lines["quantity"].to_numpy(dtype=np.float64)).all():
        raise ValueError(
            "order lines must have positive, finite quantities (cancellations are resolved upstream)"
        )
    closure_weeks = {pd.Timestamp(c) for c in closures}
    if not all(_is_week_start(c) for c in closure_weeks):
        raise ValueError("closures must be Mondays at midnight")
    if lines.empty:
        return empty_demand()

    week = week_floor(lines["ordered_at"])
    if panel_end is None:
        end = pd.Timestamp(week.max())
    else:
        end = pd.Timestamp(panel_end)
        if not _is_week_start(end):
            raise ValueError("panel_end must be a Monday at midnight")
    in_panel = np.asarray(week <= end)
    observed = (
        pd.DataFrame(
            {
                "sku": lines["sku"].astype(str).to_numpy()[in_panel],
                "week": week.to_numpy()[in_panel],
                "quantity": lines["quantity"].to_numpy(dtype=np.float64)[in_panel],
                "unit_price": lines["unit_price"].to_numpy(dtype=np.float64)[in_panel],
            }
        )
        .groupby(["sku", "week"], sort=True)
        .agg(y=("quantity", "sum"), price=("unit_price", "mean"))
    )
    if observed.empty:
        return empty_demand()

    first = observed.reset_index().groupby("sku", sort=True)["week"].min()
    end_ns = np.datetime64(end, "ns").astype(np.int64)
    first_ns = first.to_numpy(dtype="datetime64[ns]").astype(np.int64)
    n_weeks = (end_ns - first_ns) // _WEEK_NS + 1
    offsets = np.arange(n_weeks.sum()) - np.repeat(np.cumsum(n_weeks) - n_weeks, n_weeks)
    weeks = (np.repeat(first_ns, n_weeks) + offsets * _WEEK_NS).astype("datetime64[ns]")
    grid = pd.MultiIndex.from_arrays(
        [np.repeat(first.index.to_numpy(), n_weeks), weeks], names=["sku", "week"]
    )

    demand = observed.reindex(grid).reset_index()
    demand["y"] = demand["y"].fillna(0.0)
    demand["closed"] = demand["week"].isin(closure_weeks)
    demand["sku"] = demand["sku"].astype(str)
    demand["week"] = demand["week"].astype("datetime64[ns]")
    return demand.loc[:, list(DEMAND_COLUMNS)]
