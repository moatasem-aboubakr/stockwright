"""Shared product data access: a tenant's weekly demand panel, products, supply settings and the per-SKU
supply and cost parameters the decision layer needs.

Every function that reads tenant tables binds the tenant for the caller's transaction first, so row-level
security and the explicit ``org_id`` predicates agree.
"""

from __future__ import annotations

import hashlib
import hmac
import math
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from datetime import date
from typing import Any, Final

import numpy as np
import pandas as pd
from sqlalchemy import select
from sqlalchemy.orm import Session

from stockwright.app.config import Settings
from stockwright.app.db import bind_tenant
from stockwright.app.models import DemandWeekly, Product, SupplySettings
from stockwright.ml.decision import CostParameters, LeadTime

# Simulated unit economics when the merchant has not supplied costs (PREREGISTRATION §2.3): a 40 % margin.
SIMULATED_COST_SHARE: Final[float] = 0.6
PRICE_LOOKBACK_WEEKS: Final[int] = 26
MIN_LEAD_TIME_SUPPORT: Final[int] = 6
MAX_LEAD_TIME_SUPPORT: Final[int] = 52
_CUSTOMER_REF_CONTEXT: Final[bytes] = b"stockwright/customer-ref/v1"


def _scalar(value: Any) -> Any:
    if isinstance(value, bool | np.bool_):
        result: Any = bool(value)
    elif isinstance(value, int | np.integer):
        result = int(value)
    elif isinstance(value, float | np.floating):
        number = float(value)
        result = number if math.isfinite(number) else None
    elif isinstance(value, pd.Timestamp):
        result = value.date().isoformat() if value == value.normalize() else value.isoformat()
    elif isinstance(value, date):
        result = value.isoformat()
    elif value is None or isinstance(value, str):
        result = value
    else:
        result = None if pd.isna(value) else str(value)
    return result


def json_safe(value: Any) -> Any:
    """Recursively convert numpy scalars, timestamps, UUIDs and non-finite floats into JSON-safe values."""
    if isinstance(value, Mapping):
        return {str(k): json_safe(v) for k, v in value.items()}
    if isinstance(value, list | tuple | np.ndarray):
        return [json_safe(v) for v in (value.tolist() if isinstance(value, np.ndarray) else value)]
    return _scalar(value)


def customer_ref(settings: Settings, customer_id: str) -> str:
    """Keyed, irreversible reference for a customer id (HMAC-SHA256 under a key derived from
    SECRET_ENCRYPTION_KEY with domain separation). Raw customer ids are never stored."""
    key = hmac.new(settings.encryption_key, _CUSTOMER_REF_CONTEXT, hashlib.sha256).digest()
    return hmac.new(key, customer_id.strip().encode(), hashlib.sha256).hexdigest()[:32]


def load_demand(db: Session, org_id: uuid.UUID, *, skus: Sequence[str] | None = None) -> pd.DataFrame:
    """The tenant's Demand frame (ARCHITECTURE §3.2) for active products, sorted by (sku, week)."""
    bind_tenant(db, org_id)
    active = select(Product.sku).where(Product.org_id == org_id, Product.active.is_(True))
    query = select(
        DemandWeekly.sku,
        DemandWeekly.week,
        DemandWeekly.quantity,
        DemandWeekly.mean_price,
        DemandWeekly.closed,
    ).where(DemandWeekly.org_id == org_id, DemandWeekly.sku.in_(active))
    if skus is not None:
        query = query.where(DemandWeekly.sku.in_(list(skus)))
    rows = db.execute(query.order_by(DemandWeekly.sku, DemandWeekly.week)).all()
    frame = pd.DataFrame(rows, columns=["sku", "week", "y", "price", "closed"])
    frame["sku"] = frame["sku"].astype(str)
    frame["week"] = pd.to_datetime(frame["week"]).astype("datetime64[ns]")
    frame["y"] = frame["y"].astype(np.float64)
    frame["price"] = pd.to_numeric(frame["price"], errors="coerce").astype(np.float64)
    frame["closed"] = frame["closed"].astype(bool)
    return frame


def load_products(db: Session, org_id: uuid.UUID) -> dict[str, Product]:
    bind_tenant(db, org_id)
    return {p.sku: p for p in db.scalars(select(Product).where(Product.org_id == org_id))}


def supply_settings(db: Session, org_id: uuid.UUID) -> SupplySettings:
    """The organisation's supply settings, or an unsaved row holding the defaults."""
    bind_tenant(db, org_id)
    row = db.get(SupplySettings, org_id)
    if row is not None:
        return row
    defaults = SupplySettings(org_id=org_id)
    for column in SupplySettings.__table__.columns:
        if getattr(defaults, column.key, None) is None and column.default is not None:
            setattr(defaults, column.key, column.default.arg)
    return defaults


def history_matrix(demand: pd.DataFrame, skus: Sequence[str], end: pd.Timestamp, weeks: int) -> np.ndarray:
    """``(len(skus), weeks)`` demand ending at ``end`` (inclusive), NaN before a SKU's first week."""
    end = pd.Timestamp(end)
    calendar = pd.date_range(end=end, periods=weeks, freq="7D")
    window = demand.loc[(demand["week"] > end - pd.Timedelta(weeks=weeks)) & (demand["week"] <= end)]
    table = window.pivot_table(index="sku", columns="week", values="y", aggfunc="sum")
    table = table.reindex(index=list(skus), columns=calendar)
    return table.to_numpy(dtype=np.float64)


def recent_prices(demand: pd.DataFrame, end: pd.Timestamp) -> pd.Series:
    """Median weekly mean price per SKU over the last ``PRICE_LOOKBACK_WEEKS`` weeks (all weeks if none)."""
    end = pd.Timestamp(end)
    recent = demand.loc[demand["week"] > end - pd.Timedelta(weeks=PRICE_LOOKBACK_WEEKS)]
    prices = recent.groupby("sku")["price"].median()
    overall = demand.groupby("sku")["price"].median()
    return prices.combine_first(overall)


@dataclass(frozen=True)
class SupplyInputs:
    """Per-SKU decision inputs aligned with ``skus``; SKUs without any usable price are left out."""

    skus: list[str]
    lead_times: list[LeadTime]
    lead_time_source: list[str]
    costs: CostParameters
    cost_source: list[str]
    moq: np.ndarray
    case_pack: np.ndarray
    skipped: dict[str, str]


def lead_time_profile(mean_weeks: float, cv: float) -> LeadTime:
    """A lead-time distribution whose support covers the profile's bulk (at least 6 weeks, at most 52)."""
    support = math.ceil(mean_weeks * (1.0 + 3.0 * cv)) + 1
    return LeadTime(mean_weeks, cv, max_weeks=min(MAX_LEAD_TIME_SUPPORT, max(MIN_LEAD_TIME_SUPPORT, support)))


def supply_inputs(
    skus: Sequence[str],
    products: Mapping[str, Product],
    prices: pd.Series,
    supply: SupplySettings,
) -> SupplyInputs:
    """Lead times, unit economics, MOQ and case packs per SKU.

    Missing lead times fall back to the organisation defaults. A missing unit cost is simulated as
    ``SIMULATED_COST_SHARE`` x the recent median selling price (labelled ``simulated``); a missing or too low
    unit price is raised to the cost (zero margin), so lost-sales costs are never negative.
    """
    kept: list[str] = []
    lead_times: list[LeadTime] = []
    lead_source: list[str] = []
    unit_cost: list[float] = []
    unit_price: list[float] = []
    cost_source: list[str] = []
    moq: list[int] = []
    case_pack: list[int] = []
    skipped: dict[str, str] = {}
    for sku in skus:
        product = products.get(sku)
        observed = float(prices.get(sku, np.nan))
        price = product.unit_price if product is not None and product.unit_price else None
        cost = product.unit_cost if product is not None and product.unit_cost else None
        if cost is None:
            reference = price if price is not None else (observed if math.isfinite(observed) else None)
            if reference is None or reference <= 0:
                skipped[sku] = "no_price"
                continue
            cost = SIMULATED_COST_SHARE * reference
            cost_source.append("simulated")
        else:
            cost_source.append("product")
        if price is None:
            price = observed if math.isfinite(observed) and observed > 0 else cost
        kept.append(sku)
        unit_cost.append(float(cost))
        unit_price.append(float(max(price, cost)))
        if product is not None and product.lead_time_mean_weeks:
            mean = float(product.lead_time_mean_weeks)
            cv = float(
                product.lead_time_cv if product.lead_time_cv is not None else supply.default_lead_time_cv
            )
            lead_source.append("product")
        else:
            mean = float(supply.default_lead_time_mean_weeks)
            cv = float(supply.default_lead_time_cv)
            lead_source.append("default")
        lead_times.append(lead_time_profile(mean, cv))
        moq.append(int(product.moq) if product is not None else 1)
        case_pack.append(int(product.case_pack) if product is not None else 1)
    costs = CostParameters(
        unit_cost=np.asarray(unit_cost, dtype=np.float64),
        unit_price=np.asarray(unit_price, dtype=np.float64),
        holding_rate=float(supply.holding_cost_rate),
    )
    return SupplyInputs(
        skus=kept,
        lead_times=lead_times,
        lead_time_source=lead_source,
        costs=costs,
        cost_source=cost_source,
        moq=np.asarray(moq, dtype=np.int64),
        case_pack=np.asarray(case_pack, dtype=np.int64),
        skipped=skipped,
    )
