"""Synthetic order lines in the raw UCI Online Retail II schema, for the smoke run and the tests.

Everything here is simulated and seeded; nothing is derived from the real dataset. The calendar mirrors the
pre-registered one (extract from Tuesday 2009-12-01 to Friday 2011-12-09, so the first and last weeks are
partial; no rows at all in the weeks of 2009-12-28 and 2010-12-27), so the real cleaning code, the SKU filter
and the pre-registered origins all apply unchanged.

Besides plain sales the generator plants what the cleaning rules remove: bad-debt invoices (``A...``),
non-product codes (``POST``, ``M``), exact duplicate lines, cancellations of an earlier sale, unmatched
returns, and zero-price lines. Every sixth SKU starts late (after 2010-06) and so fails the 52-week history
rule at the first origin.
"""

from __future__ import annotations

from typing import Final

import numpy as np
import pandas as pd

from stockwright.ml.constants import SEED

EXTRACT_START: Final[pd.Timestamp] = pd.Timestamp("2009-12-01 08:15")
EXTRACT_END: Final[pd.Timestamp] = pd.Timestamp("2011-12-09 16:45")
CLOSURE_WEEKS: Final[tuple[pd.Timestamp, ...]] = (pd.Timestamp("2009-12-28"), pd.Timestamp("2010-12-27"))
PROFILES: Final[tuple[str, ...]] = ("smooth", "erratic", "intermittent", "lumpy")


def _weekly_demand(profile: str, n: int, season: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    if profile == "smooth":
        return rng.poisson(24 * season, n).astype(np.int64)
    if profile == "erratic":
        mean = 18 * season
        return rng.negative_binomial(1.1, 1.1 / (1.1 + mean), n).astype(np.int64)
    if profile == "intermittent":
        return ((rng.random(n) < 0.4) * (1 + rng.poisson(5, n))).astype(np.int64)
    mean = 12 * season
    hits = rng.random(n) < 0.35
    return (hits * (1 + rng.negative_binomial(0.8, 0.8 / (0.8 + mean), n))).astype(np.int64)


def make_raw_order_lines(n_skus: int = 26, seed: int = SEED) -> pd.DataFrame:
    """Raw order lines (columns as written by ``experiments/fetch_data.py``); deterministic per seed."""
    if not 4 <= n_skus <= 400:
        raise ValueError("keep the synthetic catalogue between 4 and 400 SKUs")
    rng = np.random.default_rng(seed)
    weeks = pd.date_range(EXTRACT_START.normalize() - pd.Timedelta(days=1), EXTRACT_END, freq="7D")
    open_weeks = ~weeks.isin(list(CLOSURE_WEEKS))
    week_of_year = weeks.isocalendar().week.to_numpy(dtype=np.float64)
    season = 1.0 + 0.25 * np.sin(2 * np.pi * week_of_year / 52.0) + 0.6 * (week_of_year >= 44)
    customers = np.arange(12000, 12060)

    rows: list[tuple[str, int, pd.Timestamp, float, int]] = []
    for i in range(n_skus):
        code = f"{20000 + 7 * i:05d}" + ("B" if i % 7 == 3 else "")
        profile = PROFILES[i % len(PROFILES)]
        start = 30 + (2 * i) % 40 if i % 6 == 5 else 0
        price = float(np.round(rng.uniform(0.4, 9.0), 2))
        demand = _weekly_demand(profile, weeks.size, season, rng)
        demand[start] = max(int(demand[start]), 1)
        for w in np.flatnonzero((demand > 0) & open_weeks):
            if w < start:
                continue
            n_lines = int(min(demand[w], 1 + rng.integers(0, 3)))
            cuts = np.sort(rng.choice(np.arange(1, int(demand[w])), size=n_lines - 1, replace=False))
            for qty in np.diff(np.r_[0, cuts, int(demand[w])]):
                stamp = weeks[int(w)] + pd.Timedelta(
                    days=int(rng.integers(0, 5)), minutes=int(rng.integers(480, 1050))
                )
                if EXTRACT_START <= stamp <= EXTRACT_END:
                    rows.append((code, int(qty), stamp, price, int(rng.choice(customers))))

    sales = pd.DataFrame(rows, columns=["stock_code", "quantity", "invoice_date", "price", "customer_id"])
    sales = sales.sort_values(["invoice_date", "stock_code"], kind="stable").reset_index(drop=True)
    sales.insert(0, "invoice", [str(489434 + k) for k in range(len(sales))])
    sales["description"] = "SYNTHETIC ITEM " + sales["stock_code"]
    sales["country"] = "United Kingdom"
    return _plant_cleaning_cases(sales, rng)


def _plant_cleaning_cases(sales: pd.DataFrame, rng: np.random.Generator) -> pd.DataFrame:
    """Add the rows each cleaning rule exists to remove (see the module docstring)."""
    extra: list[dict[str, object]] = []
    picks = rng.choice(len(sales), size=min(60, len(sales)), replace=False)
    for k, idx in enumerate(picks.tolist()):
        sale = sales.iloc[idx]
        when = pd.Timestamp(sale["invoice_date"])
        if k < 20:  # rule 4: cancellation of this exact sale within 30 days
            cancel_at = min(when + pd.Timedelta(days=int(rng.integers(1, 20))), EXTRACT_END)
            extra.append(
                {
                    **sale.to_dict(),
                    "invoice": f"C{sale['invoice']}",
                    "quantity": -int(sale["quantity"]),
                    "invoice_date": cancel_at,
                }
            )
        elif k < 30:  # rule 4: unmatched return (no sale of that size for that customer)
            extra.append(
                {
                    **sale.to_dict(),
                    "invoice": f"C9{sale['invoice']}",
                    "quantity": -(int(sale["quantity"]) + 997),
                    "invoice_date": when,
                }
            )
        elif k < 40:  # rule 3: exact duplicate line
            extra.append(sale.to_dict())
        elif k < 45:  # rule 1: bad-debt adjustment
            extra.append({**sale.to_dict(), "invoice": f"A{sale['invoice']}"})
        elif k < 52:  # rule 2: non-product codes
            extra.append({**sale.to_dict(), "stock_code": "POST" if k % 2 else "M", "quantity": 1})
        else:  # rule 5: zero price
            extra.append({**sale.to_dict(), "invoice": f"{sale['invoice']}9", "price": 0.0})
    planted = pd.DataFrame(extra)
    planted_weeks = pd.to_datetime(planted["invoice_date"]).dt.to_period("W-SUN").dt.start_time
    planted = planted.loc[~planted_weeks.isin(list(CLOSURE_WEEKS)).to_numpy()]  # closures stay empty
    frame = pd.concat([sales, planted], ignore_index=True)
    frame = frame.sort_values("invoice_date", kind="stable").reset_index(drop=True)
    return pd.DataFrame(
        {
            "invoice": frame["invoice"].astype(str),
            "stock_code": frame["stock_code"].astype(str),
            "description": frame["description"].astype("string"),
            "quantity": frame["quantity"].astype(np.int64),
            "invoice_date": pd.to_datetime(frame["invoice_date"]).astype("datetime64[ns]"),
            "price": frame["price"].astype(np.float64),
            "customer_id": frame["customer_id"].astype("Int64"),
            "country": frame["country"].astype("string"),
        }
    )
