"""Supply settings (ARCHITECTURE §4.2 ``supply_settings``): review period, target service level, cost and
lead-time defaults, budget cap and the merchant's current N-weeks rule. Admins edit them; every change is
audit-logged with the previous values."""

from __future__ import annotations

from typing import Any, Final

from sqlalchemy import func
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from stockwright.app.models import SupplySettings
from stockwright.app.services import audit
from stockwright.app.services.access import OrgAccess
from stockwright.app.services.panel import supply_settings

FIELDS: Final[tuple[str, ...]] = (
    "review_period_weeks",
    "service_level",
    "holding_cost_rate",
    "default_lead_time_mean_weeks",
    "default_lead_time_cv",
    "budget_cap",
    "currency",
    "rule_cover_weeks",
    "rule_lookback_weeks",
)


def as_dict(row: SupplySettings) -> dict[str, Any]:
    return {field: getattr(row, field) for field in FIELDS} | {"updated_at": row.updated_at}


def replace_settings(db: Session, access: OrgAccess, values: dict[str, Any]) -> SupplySettings:
    """Replace every setting with ``values`` (already range-validated by the API schema)."""
    current = supply_settings(db, access.org_id)
    before = {field: getattr(current, field) for field in FIELDS}
    statement = insert(SupplySettings).values(org_id=access.org_id, updated_by=access.user_id, **values)
    db.execute(
        statement.on_conflict_do_update(
            index_elements=["org_id"],
            set_={
                **{field: statement.excluded[field] for field in FIELDS},
                "updated_by": access.user_id,
                "updated_at": func.now(),
            },
        )
    )
    db.expire_all()
    row = db.get_one(SupplySettings, access.org_id)
    changes = {f: {"from": before[f], "to": values[f]} for f in FIELDS if before[f] != values[f]}
    audit.record(
        db,
        "supply_settings.updated",
        actor=access.actor,
        org_id=access.org_id,
        target_type="supply_settings",
        target_id=access.org_id,
        details={"changes": changes},
    )
    return row
