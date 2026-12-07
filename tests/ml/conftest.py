"""Shared, deterministic synthetic fixtures for the ML test-suite.

Everything here is simulated (no real data) and seeded, so every test sees identical frames. The calendar
mirrors the pre-registered panel (PREREGISTRATION §2.1, §3) so that tests can use realistic origins:
weeks 2009-12-07 ... 2011-11-28 (104 Mondays), closures 2009-12-28 and 2010-12-27, first origin 2011-04-25.

Fixtures:

calendar
    The :class:`Calendar` above.
demand
    A Demand frame (ARCHITECTURE §3.2): 24 SKUs cycling through the four Syntetos-Boylan profiles (smooth,
    erratic, intermittent, lumpy). Every fifth SKU starts late (week 40+), so it fails the 52-week history
    filter at the first origin. Zero demand and ``closed=True`` in closure weeks; ``price`` is NaN in weeks
    without a sale.
sku_profiles
    sku -> generating profile and first week (what the generator intended, not a classification).
order_lines
    OrderLines whose weekly aggregation reproduces ``demand`` exactly (every line of a week carries the
    week's price); ``order_id`` increases with time, as in a chronological shop export.
scored
    A Scored frame for two models over 6 origins x 8 horizons: Gaussian quantiles around the 8-week mean
    (``model="ma_gauss"``) and a deliberately overconfident copy (``"narrow"``), with ``cls``, ``scale``
    and a ``tenant`` assigned by the pre-registered sha256 rule.
demand_factory
    :func:`make_demand`, for tests that need another size or seed (stay within 50 SKUs and 120 weeks).
"""

from __future__ import annotations

import hashlib
from collections.abc import Callable
from dataclasses import dataclass

import numpy as np
import pandas as pd
import pytest
from scipy import stats as sps

from stockwright.ml.constants import DEMAND_COLUMNS, HORIZON, LEVELS, SEED, level_col
from stockwright.ml.data.classify import classify
from stockwright.ml.metrics import metric_scale

PROFILES = ("smooth", "erratic", "intermittent", "lumpy")


@dataclass(frozen=True)
class Calendar:
    start: pd.Timestamp
    end: pd.Timestamp
    closures: frozenset[pd.Timestamp]
    first_origin: pd.Timestamp

    @property
    def weeks(self) -> pd.DatetimeIndex:
        return pd.date_range(self.start, self.end, freq="7D")


CALENDAR = Calendar(
    start=pd.Timestamp("2009-12-07"),
    end=pd.Timestamp("2011-11-28"),
    closures=frozenset({pd.Timestamp("2009-12-28"), pd.Timestamp("2010-12-27")}),
    first_origin=pd.Timestamp("2011-04-25"),
)


def _sizes(profile: str, n: int, season: np.ndarray, rng: np.random.Generator) -> np.ndarray:
    if profile == "smooth":
        return rng.poisson(30 * season, n).astype(float)
    if profile == "erratic":
        mean = 20 * season
        return rng.negative_binomial(1.2, 1.2 / (1.2 + mean), n).astype(float)
    if profile == "intermittent":
        return ((rng.random(n) < 0.35) * (1 + rng.poisson(4, n))).astype(float)
    mean = 10 * season
    return ((rng.random(n) < 0.3) * (1 + rng.negative_binomial(0.8, 0.8 / (0.8 + mean), n))).astype(float)


def make_demand(n_skus: int = 24, n_weeks: int = 104, seed: int = SEED) -> tuple[pd.DataFrame, pd.DataFrame]:
    """Synthetic Demand frame and the per-SKU generating profile; deterministic for a given seed."""
    if not (1 <= n_skus <= 50 and 60 <= n_weeks <= 120):
        raise ValueError("keep synthetic panels small: 1..50 SKUs and 60..120 weeks")
    rng = np.random.default_rng(seed)
    weeks = pd.date_range(CALENDAR.start, periods=n_weeks, freq="7D")
    closed = weeks.isin(list(CALENDAR.closures))
    week_of_year = weeks.isocalendar().week.to_numpy(dtype=float)
    season = 1.0 + 0.3 * np.sin(2 * np.pi * week_of_year / 52) + 0.5 * (week_of_year >= 45)
    frames, profiles = [], []
    for i in range(n_skus):
        sku = f"SKU{i:03d}"
        profile = PROFILES[i % len(PROFILES)]
        start = 40 + i if i % 5 == 4 else 0
        while closed[start]:
            start += 1
        y = _sizes(profile, n_weeks, season, rng)
        y[start] = max(y[start], 1.0)
        y[closed] = 0.0
        base_price = float(rng.uniform(1.0, 10.0))
        price = np.round(base_price * (1 + rng.normal(0, 0.02, n_weeks)), 2)
        frame = pd.DataFrame(
            {"sku": sku, "week": weeks, "y": y, "price": np.where(y > 0, price, np.nan), "closed": closed}
        ).iloc[start:]
        frames.append(frame)
        profiles.append({"sku": sku, "profile": profile, "first_week": weeks[start]})
    demand = pd.concat(frames, ignore_index=True)
    demand["week"] = demand["week"].astype("datetime64[ns]")
    demand["sku"] = demand["sku"].astype(str)
    return demand.loc[:, list(DEMAND_COLUMNS)], pd.DataFrame(profiles).set_index("sku")


def make_order_lines(demand: pd.DataFrame, seed: int = SEED) -> pd.DataFrame:
    """Split each positive (sku, week) into 1-3 integer lines on random weekdays; aggregation is exact."""
    rng = np.random.default_rng(seed)
    rows: list[dict[str, object]] = []
    for sku, week, y, price in demand.loc[demand["y"] > 0, ["sku", "week", "y", "price"]].itertuples(
        index=False
    ):
        n_lines = int(min(y, 1 + rng.integers(0, 3)))
        cuts = np.sort(rng.choice(np.arange(1, int(y)), size=n_lines - 1, replace=False))
        parts = np.diff(np.r_[0, cuts, int(y)])
        for part in parts:
            offset = pd.Timedelta(days=int(rng.integers(0, 6)), hours=int(rng.integers(8, 18)))
            rows.append(
                {
                    "sku": sku,
                    "ordered_at": week + offset,
                    "quantity": float(part),
                    "unit_price": float(price),
                    "customer_id": f"C{int(rng.integers(100, 140))}",
                }
            )
    lines = pd.DataFrame(rows).sort_values(["ordered_at", "sku"], kind="stable").reset_index(drop=True)
    lines.insert(0, "order_id", [f"{500000 + i}" for i in range(len(lines))])
    lines["customer_id"] = lines["customer_id"].astype("string")
    lines["ordered_at"] = lines["ordered_at"].astype("datetime64[ns]")
    return lines


def tenant_of(sku: str) -> str:
    """Pre-registered synthetic tenancy (PREREGISTRATION §2.3)."""
    return f"T{int(hashlib.sha256(sku.encode()).hexdigest()[:8], 16) % 3}"


def make_scored(demand: pd.DataFrame, origins: pd.DatetimeIndex, horizon: int = HORIZON) -> pd.DataFrame:
    """Scored frame for a Gaussian moving-average forecaster and an overconfident copy of it."""
    z = sps.norm.ppf(LEVELS)
    pieces = []
    for origin in origins:
        history = demand.loc[demand["week"] <= origin]
        recent = history.groupby("sku").tail(8).groupby("sku")["y"]
        point, spread = recent.mean(), recent.std(ddof=1).fillna(0.0) + 1.0
        classes, scale = classify(demand, origin), metric_scale(demand, origin)
        future = demand.loc[
            (demand["week"] > origin) & (demand["week"] <= origin + pd.Timedelta(weeks=horizon))
        ]
        for model, width in (("ma_gauss", 1.0), ("narrow", 0.3)):
            frame = future[["sku", "week", "y"]].copy()
            frame["origin"] = origin
            frame["h"] = ((frame["week"] - origin) / pd.Timedelta(weeks=1)).astype(int)
            frame["model"] = model
            mu = point.reindex(frame["sku"]).to_numpy()
            sd = width * spread.reindex(frame["sku"]).to_numpy()
            quantiles = np.maximum(mu[:, None] + sd[:, None] * z[None, :], 0.0)
            for j, q in enumerate(LEVELS):
                frame[level_col(q)] = quantiles[:, j]
            frame["cls"] = classes.reindex(frame["sku"]).to_numpy()
            frame["scale"] = scale.reindex(frame["sku"]).to_numpy()
            frame["tenant"] = frame["sku"].map(tenant_of)
            pieces.append(frame)
    return pd.concat(pieces, ignore_index=True)


@pytest.fixture(scope="session")
def _panel() -> tuple[pd.DataFrame, pd.DataFrame]:
    return make_demand()


@pytest.fixture
def calendar() -> Calendar:
    return CALENDAR


@pytest.fixture
def demand(_panel: tuple[pd.DataFrame, pd.DataFrame]) -> pd.DataFrame:
    return _panel[0].copy()


@pytest.fixture
def sku_profiles(_panel: tuple[pd.DataFrame, pd.DataFrame]) -> pd.DataFrame:
    return _panel[1].copy()


@pytest.fixture(scope="session")
def _order_lines(_panel: tuple[pd.DataFrame, pd.DataFrame]) -> pd.DataFrame:
    return make_order_lines(_panel[0])


@pytest.fixture
def order_lines(_order_lines: pd.DataFrame) -> pd.DataFrame:
    return _order_lines.copy()


@pytest.fixture(scope="session")
def _scored(_panel: tuple[pd.DataFrame, pd.DataFrame]) -> pd.DataFrame:
    origins = pd.date_range(CALENDAR.first_origin, periods=6, freq="7D")
    return make_scored(_panel[0], origins)


@pytest.fixture
def scored(_scored: pd.DataFrame) -> pd.DataFrame:
    return _scored.copy()


@pytest.fixture
def demand_factory() -> Callable[..., tuple[pd.DataFrame, pd.DataFrame]]:
    return make_demand
