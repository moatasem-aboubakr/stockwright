"""One-to-one matching of cancellation lines to the sales they cancel (PREREGISTRATION §2.1 rule 4).

A cancellation with a customer id removes one earlier sale line with the same customer, SKU and absolute
quantity, placed at most ``window`` before the cancellation; among eligible sales the most recent one is
taken. Cancellations are processed in chronological order and each sale can be removed at most once.

Within one (customer, sku, |quantity|) key, events are swept in time order with sales placed before
cancellations at equal timestamps (a sale at the same instant counts as earlier). Unmatched sales sit on a
stack whose top is the most recent; a cancellation pops the top if it is inside the window. If the top is too
old, every sale below it is older still, so the stack can be cleared: no later cancellation can reach them.
That makes the sweep linear in the number of candidate rows.
"""

from __future__ import annotations

from dataclasses import dataclass

import numpy as np
import pandas as pd

CANCELLATION_WINDOW: pd.Timedelta = pd.Timedelta(days=30)

_SALE = 0
_CANCEL = 1


@dataclass(frozen=True)
class CancellationMatch:
    """Boolean masks aligned with the input rows."""

    sale_removed: np.ndarray
    cancellation_matched: np.ndarray

    @property
    def n_matched(self) -> int:
        return int(self.cancellation_matched.sum())


def match_cancellations(
    *,
    customer: pd.Series,
    sku: pd.Series,
    quantity: pd.Series,
    timestamp: pd.Series,
    is_sale: np.ndarray,
    is_cancellation: np.ndarray,
    window: pd.Timedelta = CANCELLATION_WINDOW,
) -> CancellationMatch:
    """Match cancellation rows to sale rows; all inputs are aligned row-wise (positional).

    Rows without a customer id never match. ``quantity`` may carry the cancellation sign: matching uses the
    absolute value.
    """
    n = len(customer)
    for name, values in (("sku", sku), ("quantity", quantity), ("timestamp", timestamp)):
        if len(values) != n:
            raise ValueError(f"{name} has {len(values)} rows, expected {n}")
    if is_sale.shape != (n,) or is_cancellation.shape != (n,):
        raise ValueError("is_sale and is_cancellation must be boolean arrays with one entry per row")
    if np.any(is_sale & is_cancellation):
        raise ValueError("a row cannot be both a sale and a cancellation")

    sale_removed = np.zeros(n, dtype=bool)
    cancellation_matched = np.zeros(n, dtype=bool)
    has_customer = customer.notna().to_numpy()
    cancel_rows = np.flatnonzero(is_cancellation & has_customer)
    if cancel_rows.size == 0:
        return CancellationMatch(sale_removed, cancellation_matched)

    events = pd.DataFrame(
        {
            "customer": customer.astype("string").to_numpy(),
            "sku": sku.astype("string").to_numpy(),
            "absq": np.abs(pd.to_numeric(quantity).to_numpy(dtype=np.float64)),
            "t": pd.to_datetime(timestamp).to_numpy(dtype="datetime64[ns]").astype(np.int64),
            "pos": np.arange(n),
        }
    )
    keys = ["customer", "sku", "absq"]
    cancels = events.iloc[cancel_rows].assign(kind=_CANCEL)
    sale_rows = np.flatnonzero(is_sale & has_customer)
    sales = events.iloc[sale_rows].merge(cancels[keys].drop_duplicates(), on=keys, how="inner")
    candidates = pd.concat([sales.assign(kind=_SALE), cancels], ignore_index=True)
    candidates["group"] = candidates.groupby(keys, sort=False).ngroup()
    candidates = candidates.sort_values(["group", "t", "kind", "pos"], kind="stable")

    groups = candidates["group"].to_numpy()
    times = candidates["t"].to_numpy()
    kinds = candidates["kind"].to_numpy()
    positions = candidates["pos"].to_numpy()
    window_ns = int(window.value)

    stack: list[tuple[int, int]] = []
    current_group = -1
    for group, t, kind, pos in zip(
        groups.tolist(), times.tolist(), kinds.tolist(), positions.tolist(), strict=True
    ):
        if group != current_group:
            stack.clear()
            current_group = group
        if kind == _SALE:
            stack.append((t, pos))
            continue
        if not stack:
            continue
        sale_time, sale_pos = stack[-1]
        if t - sale_time <= window_ns:
            stack.pop()
            sale_removed[sale_pos] = True
            cancellation_matched[pos] = True
        else:
            stack.clear()
    return CancellationMatch(sale_removed, cancellation_matched)
