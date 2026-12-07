"""Catalogue (ARCHITECTURE §5 Data; PRD FR-5): SKUs with demand class, history statistics and data-quality
flags; per-SKU weekly history; product edits.

Classes follow ``ml.data.classify`` (Syntetos-Boylan over every week of the SKU's series up to the panel end,
closures included, population variance of the positive sizes). They are computed in SQL from per-SKU
aggregates so a page of a large catalogue does not load the whole demand panel; the thresholds are the
library's constants and ``tests/product`` checks the SQL against ``classify``.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import date
from typing import Any, Final

from sqlalchemy import select, text
from sqlalchemy.orm import Session

from stockwright.app.config import Settings
from stockwright.app.db import bind_tenant, utcnow
from stockwright.app.errors import BadRequestError, not_found
from stockwright.app.models import DemandWeekly, InventorySnapshot, Product
from stockwright.app.services import audit
from stockwright.app.services.access import OrgAccess
from stockwright.ml.data.classify import ADI_CUTOFF, CV2_CUTOFF

STALE_SALES_WEEKS: Final[int] = 13
SORTS: Final[dict[str, str]] = {
    "sku": "sku ASC",
    "-sku": "sku DESC",
    "total": "total_units ASC NULLS FIRST, sku",
    "-total": "total_units DESC NULLS LAST, sku",
    "recent": "mean_recent ASC NULLS FIRST, sku",
    "-recent": "mean_recent DESC NULLS LAST, sku",
}
EDITABLE_FIELDS: Final[tuple[str, ...]] = (
    "description",
    "unit_cost",
    "unit_price",
    "moq",
    "case_pack",
    "lead_time_mean_weeks",
    "lead_time_cv",
    "active",
)

_CATALOG_CTES: Final[str] = """
WITH bounds AS (
    SELECT max(week) AS panel_end FROM demand_weekly WHERE org_id = :org
), stats AS (
    SELECT d.sku,
           count(*) AS weeks,
           count(*) FILTER (WHERE d.quantity > 0) AS nonzero_weeks,
           avg(d.quantity) FILTER (WHERE d.quantity > 0) AS mean_positive,
           var_pop(d.quantity) FILTER (WHERE d.quantity > 0) AS var_positive,
           sum(d.quantity) AS total_units,
           min(d.week) AS first_week,
           max(d.week) FILTER (WHERE d.quantity > 0) AS last_sale_week,
           avg(d.quantity) FILTER (WHERE d.week > b.panel_end - 56) AS mean_recent
      FROM demand_weekly d CROSS JOIN bounds b
     WHERE d.org_id = :org
     GROUP BY d.sku
), quarantine AS (
    SELECT q.raw ->> 'sku' AS sku, count(*) AS rows
      FROM quarantine_rows q
     WHERE q.org_id = :org
     GROUP BY 1
), inventory AS (
    SELECT DISTINCT ON (i.sku) i.sku, i.as_of, i.on_hand, i.on_order
      FROM inventory_snapshots i
     WHERE i.org_id = :org
     ORDER BY i.sku, i.as_of DESC
), catalog AS (
    SELECT p.sku, p.description, p.active, p.unit_cost, p.unit_price, p.moq, p.case_pack,
           p.lead_time_mean_weeks, p.lead_time_cv,
           s.weeks, s.nonzero_weeks, s.total_units, s.first_week, s.last_sale_week, s.mean_recent,
           s.weeks::double precision / NULLIF(s.nonzero_weeks, 0) AS adi,
           s.var_positive / NULLIF(s.mean_positive * s.mean_positive, 0) AS cv2,
           CASE
             WHEN COALESCE(s.nonzero_weeks, 0) = 0 THEN NULL
             WHEN s.weeks::double precision / s.nonzero_weeks < :adi_cutoff
                  AND COALESCE(s.var_positive / NULLIF(s.mean_positive * s.mean_positive, 0), 0) < :cv2_cutoff
               THEN 'smooth'
             WHEN s.weeks::double precision / s.nonzero_weeks < :adi_cutoff THEN 'erratic'
             WHEN COALESCE(s.var_positive / NULLIF(s.mean_positive * s.mean_positive, 0), 0) < :cv2_cutoff
               THEN 'intermittent'
             ELSE 'lumpy'
           END AS cls,
           COALESCE(q.rows, 0) AS quarantined_rows,
           i.as_of AS inventory_as_of, i.on_hand, i.on_order,
           (SELECT panel_end FROM bounds) AS panel_end
      FROM products p
      LEFT JOIN stats s ON s.sku = p.sku
      LEFT JOIN quarantine q ON q.sku = p.sku
      LEFT JOIN inventory i ON i.sku = p.sku
     WHERE p.org_id = :org
)
"""
_CATALOG_FILTER: Final[str] = """
 WHERE (CAST(:pattern AS text) IS NULL
        OR sku ILIKE :pattern ESCAPE '\\'
        OR description ILIKE :pattern ESCAPE '\\')
   AND (CAST(:cls AS text) IS NULL OR cls = :cls)
"""
# Bandit's B608 (SQL built from strings) is a false positive on these statements: they only join the
# module-level literals above, and the one runtime value, ``{order}``, is a SORTS value whose key
# list_catalog checks first, so no request text reaches the SQL other than as a bound parameter.
_CATALOG_SQL: Final[str] = (
    _CATALOG_CTES
    + """
SELECT *, count(*) OVER () AS total_count
  FROM catalog"""  # nosec B608
    + _CATALOG_FILTER
    + """ ORDER BY {order}
 LIMIT :limit OFFSET :offset
"""
)
# The window count rides on the page's rows, so a page past the last item has none to read it from; that case
# counts separately so ``total`` stays the true filtered total (as on the other list endpoints).
_CATALOG_COUNT_SQL: Final[str] = (
    _CATALOG_CTES
    + """
SELECT count(*)
  FROM catalog"""  # nosec B608
    + _CATALOG_FILTER
)
# One SKU has its own statement. Sharing the page statement (with an "all SKUs or this one" predicate) let a
# connection's cached generic plan, settled by page requests, compute every SKU's statistics for a single SKU;
# a plain equality is pushed into the per-SKU aggregates in every plan (docs/benchmarks/BENCHMARKS.md).
_CATALOG_ENTRY_SQL: Final[str] = (
    _CATALOG_CTES
    + """
SELECT *, 1 AS total_count
  FROM catalog
 WHERE sku = :sku
"""  # nosec B608
)


@dataclass(frozen=True)
class CatalogPage:
    items: list[dict[str, Any]]
    total: int


def _like_pattern(query: str | None) -> str | None:
    if query is None or not query.strip():
        return None
    escaped = query.strip().replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    return f"%{escaped}%"


def _quality_flags(row: dict[str, Any], settings: Settings) -> list[str]:
    flags: list[str] = []
    if not row["active"]:
        flags.append("inactive")
    if row["weeks"] is None:
        flags.append("no_sales_history")
    elif row["weeks"] < settings.backtest_min_history_weeks:
        flags.append("short_history")
    last_sale: date | None = row["last_sale_week"]
    panel_end: date | None = row["panel_end"]
    if (
        last_sale is not None
        and panel_end is not None
        and (panel_end - last_sale).days >= 7 * STALE_SALES_WEEKS
    ):
        flags.append("no_recent_sales")
    if row["quarantined_rows"]:
        flags.append("quarantined_rows")
    if row["unit_cost"] is None:
        flags.append("missing_unit_cost")
    if row["inventory_as_of"] is None:
        flags.append("no_inventory_snapshot")
    return flags


def _item(row: dict[str, Any], settings: Settings) -> dict[str, Any]:
    item = {key: row[key] for key in row if key not in ("total_count", "panel_end")}
    item["quality_flags"] = _quality_flags(row, settings)
    for key in ("total_units", "mean_recent", "adi", "cv2", "on_hand", "on_order"):
        if item.get(key) is not None:
            item[key] = float(item[key])
    return item


def list_catalog(
    db: Session,
    settings: Settings,
    org_id: uuid.UUID,
    *,
    query: str | None,
    demand_class: str | None,
    sort: str,
    offset: int,
    limit: int,
) -> CatalogPage:
    if sort not in SORTS:
        raise BadRequestError("invalid_sort", f"sort must be one of {sorted(SORTS)}")
    bind_tenant(db, org_id)
    params = {
        "org": org_id,
        "adi_cutoff": ADI_CUTOFF,
        "cv2_cutoff": CV2_CUTOFF,
        "pattern": _like_pattern(query),
        "cls": demand_class,
    }
    rows = db.execute(
        text(_CATALOG_SQL.format(order=SORTS[sort])), {**params, "limit": limit, "offset": offset}
    ).mappings()
    records = [dict(r) for r in rows]
    if records:
        total = int(records[0]["total_count"])
    elif offset > 0:
        total = int(db.execute(text(_CATALOG_COUNT_SQL), params).scalar_one())
    else:
        total = 0
    return CatalogPage(items=[_item(r, settings) for r in records], total=total)


def catalog_entry(db: Session, settings: Settings, org_id: uuid.UUID, sku: str) -> dict[str, Any]:
    bind_tenant(db, org_id)
    row = (
        db.execute(
            text(_CATALOG_ENTRY_SQL),
            {"org": org_id, "adi_cutoff": ADI_CUTOFF, "cv2_cutoff": CV2_CUTOFF, "sku": sku},
        )
        .mappings()
        .one_or_none()
    )
    if row is None:
        raise not_found("sku")
    return _item(dict(row), settings)


def sku_detail(db: Session, settings: Settings, org_id: uuid.UUID, sku: str) -> dict[str, Any]:
    entry = catalog_entry(db, settings, org_id, sku)
    history = db.execute(
        select(DemandWeekly.week, DemandWeekly.quantity, DemandWeekly.mean_price, DemandWeekly.closed)
        .where(DemandWeekly.org_id == org_id, DemandWeekly.sku == sku)
        .order_by(DemandWeekly.week)
    ).all()
    snapshots = db.scalars(
        select(InventorySnapshot)
        .where(InventorySnapshot.org_id == org_id, InventorySnapshot.sku == sku)
        .order_by(InventorySnapshot.as_of.desc())
        .limit(12)
    )
    return {
        **entry,
        "history": [
            {"week": week, "quantity": float(quantity), "mean_price": price, "closed": closed}
            for week, quantity, price, closed in history
        ],
        "inventory": [
            {"as_of": s.as_of, "on_hand": float(s.on_hand), "on_order": float(s.on_order)} for s in snapshots
        ],
    }


def update_product(db: Session, access: OrgAccess, sku: str, changes: dict[str, Any]) -> Product:
    """Apply the provided fields; every change is audit-logged with its previous value."""
    unknown = sorted(set(changes) - set(EDITABLE_FIELDS))
    if unknown:
        raise BadRequestError("invalid_fields", f"These fields cannot be edited: {', '.join(unknown)}")
    if not changes:
        raise BadRequestError("no_changes", "Provide at least one field to change.")
    bind_tenant(db, access.org_id)
    product = db.scalars(
        select(Product).where(Product.org_id == access.org_id, Product.sku == sku).with_for_update()
    ).one_or_none()
    if product is None:
        raise not_found("sku")
    # The rule is checked only when the request sets a cost or a price, so a product stored before the rule
    # (or from an older upload) can still be deactivated or have its other fields edited.
    unit_cost = changes.get("unit_cost", product.unit_cost)
    unit_price = changes.get("unit_price", product.unit_price)
    if (
        {"unit_cost", "unit_price"} & changes.keys()
        and unit_cost is not None
        and unit_price is not None
        and unit_price < unit_cost
    ):
        raise BadRequestError("price_below_cost", "The unit price must be at least the unit cost.")
    diff: dict[str, dict[str, Any]] = {}
    for field, value in changes.items():
        previous = getattr(product, field)
        if previous != value:
            diff[field] = {"from": previous, "to": value}
            setattr(product, field, value)
    if diff:
        product.updated_at = utcnow()
        audit.record(
            db,
            "product.updated",
            actor=access.actor,
            org_id=access.org_id,
            target_type="product",
            target_id=sku,
            details={"changes": diff},
        )
    return product
