"""Order proposals (ARCHITECTURE §3.8, §5 Orders; PRD FR-9).

A proposal turns the latest (or a chosen) forecast run into whole-unit orders: demand sample paths from the
calibrated quantiles (Gaussian copula with each SKU's lag-1 autocorrelation), the order-up-to level S at the
target service level over the protection interval (review period + sampled lead time), then MOQ and
case-pack rounding and the budget cap (``ml.decision.propose_orders``). Inventory position is the latest
snapshot's on-hand plus on-order. Every line explains itself in ``details``: S, inventory position, the
protection-demand quantiles behind S, expected fill and costs for the cycle, the rounding applied, and what
the merchant's N-weeks rule would have ordered.

Approval: admins and owners approve or reject drafts; the approver must not be the creator unless no other
admin or owner could decide. A forecast whose model has since been rolled back (``rejected``) can neither
back a new proposal nor have a draft built from it approved (409 ``stale_forecast``): re-forecast with the
restored champion first. Only approved proposals are exported, as CSV with formula-injection
escaping; every export is audit-logged.
"""

from __future__ import annotations

import csv
import io
import uuid
from datetime import datetime, timedelta
from typing import Any, Final

import numpy as np
import pandas as pd
from sqlalchemy import func, insert, select
from sqlalchemy.orm import Session

from stockwright.app.config import Settings
from stockwright.app.db import bind_tenant
from stockwright.app.errors import ConflictError, ForbiddenError, not_found
from stockwright.app.models import (
    ForecastRun,
    InventorySnapshot,
    Membership,
    ModelStage,
    ModelVersion,
    OrderProposal,
    ProposalStatus,
    ProposedOrderLine,
    Role,
    User,
)
from stockwright.app.security.rate_limit import RateLimiter
from stockwright.app.security.spreadsheet import csv_cell
from stockwright.app.services import audit
from stockwright.app.services.access import OrgAccess
from stockwright.app.services.audit import Actor
from stockwright.app.services.forecasting import get_run, latest_run, quantile_cube
from stockwright.app.services.panel import (
    history_matrix,
    json_safe,
    load_demand,
    load_products,
    recent_prices,
    supply_inputs,
    supply_settings,
)
from stockwright.ml.constants import LEVELS
from stockwright.ml.decision import ProtectionDemand, merchant_order_up_to, order_up_to, propose_orders
from stockwright.ml.paths import lag1_autocorrelation, sample_paths

# Rate-limit bucket of member-requested proposals, per organisation (weekly cycles are not limited).
PROPOSAL_BUCKET: Final[str] = "proposal_org"

RHO_LOOKBACK_WEEKS: Final[int] = 52
PROTECTION_QUANTILES: Final[tuple[float, ...]] = (0.5, 0.8, 0.95, 0.99)
MAX_SKIPPED_LISTED: Final[int] = 200
EXPORT_COLUMNS: Final[tuple[str, ...]] = (
    "sku",
    "description",
    "quantity",
    "unit_cost",
    "line_cost",
    "currency",
    "order_week",
    "moq",
    "case_pack",
    "cost_source",
)
# Decimal places kept for a merchant-entered unit cost: strips binary float noise, keeps sub-cent prices.
EXPORT_UNIT_COST_DECIMALS: Final[int] = 6


def _latest_snapshots(db: Session, org_id: uuid.UUID) -> dict[str, InventorySnapshot]:
    latest = (
        select(InventorySnapshot.sku, func.max(InventorySnapshot.as_of).label("as_of"))
        .where(InventorySnapshot.org_id == org_id)
        .group_by(InventorySnapshot.sku)
        .subquery()
    )
    rows = db.scalars(
        select(InventorySnapshot)
        .join(latest, (latest.c.sku == InventorySnapshot.sku) & (latest.c.as_of == InventorySnapshot.as_of))
        .where(InventorySnapshot.org_id == org_id)
    )
    return {row.sku: row for row in rows}


def _concat_demand(parts: list[ProtectionDemand], review_period: int) -> ProtectionDemand:
    return ProtectionDemand(
        lead=np.concatenate([p.lead for p in parts]),
        protection=np.concatenate([p.protection for p in parts]),
        lead_times=np.concatenate([p.lead_times for p in parts]),
        review_period=review_period,
        extrapolated=np.concatenate([p.extrapolated for p in parts]),
    )


def _refuse_rolled_back(model: ModelVersion) -> None:
    """Orders must not rest on a forecast from a model that was rolled back (``rejected``) since it ran."""
    if model.stage == ModelStage.REJECTED.value:
        raise ConflictError(
            "stale_forecast",
            "This forecast comes from a model that was rolled back; run a new forecast with the champion.",
            details={"model_version_id": str(model.id)},
        )


def build_proposal(
    db: Session,
    settings: Settings,
    org_id: uuid.UUID,
    *,
    run_id: uuid.UUID | None,
    created_by: uuid.UUID | None,
    actor: Actor,
    now: datetime,
) -> OrderProposal:
    """Compute and store a draft proposal in the caller's transaction."""
    bind_tenant(db, org_id)
    if run_id is not None:
        run, model = get_run(db, org_id, run_id)
    else:
        found = latest_run(db, org_id)
        if found is None:
            raise ConflictError("no_forecast", "Run a forecast before creating an order proposal.")
        run, model = found
    _refuse_rolled_back(model)
    supply = supply_settings(db, org_id)
    products = load_products(db, org_id)
    snapshots = _latest_snapshots(db, org_id)
    skus, cube = quantile_cube(db, org_id, run.id)
    demand = load_demand(db, org_id)
    origin = pd.Timestamp(run.origin)
    # The run's SKUs were fixed when it was forecast; a product deactivated since then must not be ordered.
    inactive = {sku for sku in skus if sku in products and not products[sku].active}
    skipped: dict[str, str] = dict.fromkeys(inactive, "inactive")
    skipped |= {sku: "no_inventory_snapshot" for sku in skus if sku not in inactive and sku not in snapshots}
    with_stock = [sku for sku in skus if sku not in inactive and sku in snapshots]
    inputs = supply_inputs(with_stock, products, recent_prices(demand, origin), supply)
    skipped.update(inputs.skipped)
    index = {sku: i for i, sku in enumerate(skus)}
    order = inputs.skus
    rows = np.array([index[s] for s in order], dtype=np.int64)

    proposal = OrderProposal(org_id=org_id, forecast_run_id=run.id, created_by=created_by)
    db.add(proposal)
    db.flush()
    budget = float(supply.budget_cap) if supply.budget_cap is not None else None
    lines: list[dict[str, Any]] = []
    totals: dict[str, Any] = {
        "forecast_origin": run.origin.isoformat(),
        "model_version_id": str(run.model_version_id),
        "order_week": (run.origin + timedelta(weeks=1)).isoformat(),
        "currency": supply.currency,
        "service_level": float(supply.service_level),
        "review_period_weeks": int(supply.review_period_weeks),
        "budget_cap": budget,
        "rule": {
            "cover_weeks": int(supply.rule_cover_weeks),
            "lookback_weeks": int(supply.rule_lookback_weeks),
        },
    }
    if order:
        lines, plan_totals = _plan_lines(
            settings,
            demand,
            cube=cube[rows],
            order=order,
            origin=origin,
            inputs=inputs,
            snapshots=snapshots,
            supply=supply,
            budget=budget,
            run_id=run.id,
        )
        totals |= plan_totals
    else:
        totals |= {"lines": 0, "lines_ordered": 0, "units": 0, "order_cost": 0.0, "budget_binding": False}
    totals["skipped_count"] = len(skipped)
    totals["skipped_by_reason"] = pd.Series(list(skipped.values()), dtype=object).value_counts().to_dict()
    totals["skipped"] = dict(sorted(skipped.items())[:MAX_SKIPPED_LISTED])
    proposal.totals = json_safe(totals)
    for line in lines:
        line["proposal_id"] = proposal.id
        line["org_id"] = org_id
    if lines:
        db.execute(insert(ProposedOrderLine), lines)
    audit.record(
        db,
        "order_proposal.created",
        actor=actor,
        org_id=org_id,
        target_type="order_proposal",
        target_id=proposal.id,
        details={"forecast_run_id": str(run.id), "lines_ordered": totals.get("lines_ordered", 0)},
    )
    return proposal


def _plan_lines(
    settings: Settings,
    demand: pd.DataFrame,
    *,
    cube: np.ndarray,
    order: list[str],
    origin: pd.Timestamp,
    inputs: Any,
    snapshots: dict[str, InventorySnapshot],
    supply: Any,
    budget: float | None,
    run_id: uuid.UUID,
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    n = len(order)
    review = int(supply.review_period_weeks)
    service = float(supply.service_level)
    rng = np.random.default_rng(run_id.int % (2**63))
    rho = lag1_autocorrelation(history_matrix(demand, order, origin, RHO_LOOKBACK_WEEKS))
    levels = np.empty(n)
    parts: list[ProtectionDemand] = []
    for start in range(0, n, settings.decision_sku_chunk):
        stop = min(n, start + settings.decision_sku_chunk)
        paths = sample_paths(cube[start:stop], LEVELS, rho[start:stop], settings.decision_sample_paths, rng)
        target = order_up_to(paths, inputs.lead_times[start:stop], review, service, rng)
        levels[start:stop] = target.level
        parts.append(target.demand)
    protection = _concat_demand(parts, review)
    on_hand = np.array([float(snapshots[s].on_hand) for s in order])
    on_order = np.array([float(snapshots[s].on_order) for s in order])
    position = on_hand + on_order
    plan = propose_orders(
        levels,
        position,
        protection,
        costs=inputs.costs,
        moq=inputs.moq,
        case_pack=inputs.case_pack,
        budget=budget,
    )
    recent = history_matrix(demand, order, origin, int(supply.rule_lookback_weeks))
    rule_level = merchant_order_up_to(recent, float(supply.rule_cover_weeks), int(supply.rule_lookback_weeks))
    rule_plan = propose_orders(
        rule_level, position, protection, costs=inputs.costs, moq=inputs.moq, case_pack=inputs.case_pack
    )
    protection_q = np.quantile(protection.protection, PROTECTION_QUANTILES, axis=1).T
    shortfall = np.maximum(np.ceil(levels - position), 0.0)
    order_week = (origin + pd.Timedelta(weeks=1)).date()
    lines: list[dict[str, Any]] = []
    for i, sku in enumerate(order):
        lead = inputs.lead_times[i]
        details = {
            "order_up_to": levels[i],
            "inventory_position": position[i],
            "on_hand": on_hand[i],
            "on_order": on_order[i],
            "inventory_as_of": snapshots[sku].as_of,
            "service_level": service,
            "review_period_weeks": review,
            "protection_demand": {f"{q:g}": protection_q[i, k] for k, q in enumerate(PROTECTION_QUANTILES)},
            "expected_lead_time_demand": float(protection.lead[i].mean()),
            "expected_cycle_demand": float(protection.cycle_demand[i]),
            "extrapolated_beyond_horizon": bool(protection.extrapolated[i]),
            "lead_time": {"mean_weeks": lead.mean_weeks, "cv": lead.cv, "source": inputs.lead_time_source[i]},
            "unit_cost": inputs.costs.unit_cost[i],
            "unit_price": inputs.costs.unit_price[i],
            "cost_source": inputs.cost_source[i],
            "expected_fill_rate": plan.expected_fill_rate[i],
            "expected_holding_cost": plan.expected_holding_cost[i],
            "expected_lost_sales_cost": plan.expected_lost_sales_cost[i],
            "order_cost": plan.order_cost[i],
            "rounding": {
                "shortfall_units": shortfall[i],
                "moq": int(inputs.moq[i]),
                "case_pack": int(inputs.case_pack[i]),
                "after_rounding": int(plan.unconstrained_quantity[i]),
                "budget_trimmed": bool(plan.quantity[i] < plan.unconstrained_quantity[i]),
            },
            "rule": {
                "cover_weeks": int(supply.rule_cover_weeks),
                "lookback_weeks": int(supply.rule_lookback_weeks),
                "order_up_to": rule_level[i],
                "quantity": int(rule_plan.quantity[i]),
                "expected_fill_rate": rule_plan.expected_fill_rate[i],
                "order_cost": rule_plan.order_cost[i],
            },
        }
        lines.append(
            {
                "sku": sku,
                "quantity": float(plan.quantity[i]),
                "order_week": order_week,
                "order_up_to": float(levels[i]),
                "inventory_position": float(position[i]),
                "expected_fill_rate": float(np.clip(plan.expected_fill_rate[i], 0.0, 1.0)),
                "expected_cost": float(plan.order_cost[i]),
                "details": json_safe(details),
            }
        )
    cycle = protection.cycle_demand
    weights = cycle.sum()
    totals = {
        "lines": n,
        "lines_ordered": int((plan.quantity > 0).sum()),
        "units": int(plan.quantity.sum()),
        "order_cost": plan.total_cost,
        "budget_binding": plan.budget_binding,
        "unconstrained_order_cost": float(plan.unconstrained_quantity @ inputs.costs.unit_cost),
        "expected_fill_rate": float(plan.expected_fill_rate @ cycle / weights) if weights > 0 else 1.0,
        "expected_holding_cost": float(plan.expected_holding_cost.sum()),
        "expected_lost_sales_cost": float(plan.expected_lost_sales_cost.sum()),
        "simulated_costs": "simulated" in inputs.cost_source,
        "rule_comparison": {
            "units": int(rule_plan.quantity.sum()),
            "order_cost": rule_plan.total_cost,
            "expected_fill_rate": float(rule_plan.expected_fill_rate @ cycle / weights)
            if weights > 0
            else 1.0,
        },
    }
    return lines, totals


def create_proposal(
    db: Session,
    settings: Settings,
    limiter: RateLimiter,
    access: OrgAccess,
    *,
    run_id: uuid.UUID | None,
    now: datetime,
) -> OrderProposal:
    """Draft a proposal for a member's request; draws from the organisation's proposal budget first."""
    limiter.enforce(PROPOSAL_BUCKET, str(access.org_id), settings.rate_limit_proposal_org)
    return build_proposal(
        db, settings, access.org_id, run_id=run_id, created_by=access.user_id, actor=access.actor, now=now
    )


def list_proposals(
    db: Session, org_id: uuid.UUID, *, status: ProposalStatus | None, offset: int, limit: int
) -> tuple[list[OrderProposal], int]:
    bind_tenant(db, org_id)
    query = select(OrderProposal).where(OrderProposal.org_id == org_id)
    if status is not None:
        query = query.where(OrderProposal.status == status.value)
    total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
    rows = db.scalars(
        query.order_by(OrderProposal.created_at.desc(), OrderProposal.id).offset(offset).limit(limit)
    )
    return list(rows), int(total)


def get_proposal(
    db: Session, org_id: uuid.UUID, proposal_id: uuid.UUID, *, lock: bool = False
) -> OrderProposal:
    bind_tenant(db, org_id)
    query = select(OrderProposal).where(OrderProposal.org_id == org_id, OrderProposal.id == proposal_id)
    if lock:
        query = query.with_for_update()
    proposal = db.scalars(query).one_or_none()
    if proposal is None:
        raise not_found("order_proposal")
    return proposal


def proposal_lines(db: Session, org_id: uuid.UUID, proposal_id: uuid.UUID) -> list[ProposedOrderLine]:
    return list(
        db.scalars(
            select(ProposedOrderLine)
            .where(ProposedOrderLine.org_id == org_id, ProposedOrderLine.proposal_id == proposal_id)
            .order_by(ProposedOrderLine.quantity.desc(), ProposedOrderLine.sku)
        )
    )


def _other_deciders(db: Session, org_id: uuid.UUID, user_id: uuid.UUID | None) -> int:
    """Members other than ``user_id`` who may approve or reject proposals (admins and owners).

    Self-approval is refused only when someone else could decide; counting every member would leave a
    proposal by the only admin of an organisation that also has analysts or viewers undecidable."""
    return int(
        db.scalar(
            select(func.count())
            .select_from(Membership)
            .join(User, User.id == Membership.user_id)
            .where(
                Membership.org_id == org_id,
                Membership.user_id != user_id,
                Membership.role.in_([Role.OWNER.value, Role.ADMIN.value]),
                User.deleted_at.is_(None),
            )
        )
        or 0
    )


def decide(
    db: Session, access: OrgAccess, proposal_id: uuid.UUID, *, approve: bool, now: datetime
) -> OrderProposal:
    proposal = get_proposal(db, access.org_id, proposal_id, lock=True)
    if proposal.status != ProposalStatus.DRAFT.value:
        raise ConflictError(
            "proposal_not_draft",
            "Only draft proposals can be approved or rejected.",
            details={"status": proposal.status},
        )
    if approve:
        _refuse_rolled_back(get_run(db, access.org_id, proposal.forecast_run_id)[1])
    if (
        proposal.created_by is not None
        and proposal.created_by == access.user_id
        and _other_deciders(db, access.org_id, access.user_id) > 0
    ):
        raise ForbiddenError(
            "self_approval_forbidden", "Another admin must approve or reject a proposal you created."
        )
    proposal.status = (ProposalStatus.APPROVED if approve else ProposalStatus.REJECTED).value
    proposal.decided_by = access.user_id
    proposal.decided_at = now
    audit.record(
        db,
        "order_proposal.approved" if approve else "order_proposal.rejected",
        actor=access.actor,
        org_id=access.org_id,
        target_type="order_proposal",
        target_id=proposal.id,
        details={"created_by": str(proposal.created_by) if proposal.created_by else None},
    )
    return proposal


def export_csv(db: Session, access: OrgAccess, proposal_id: uuid.UUID) -> tuple[str, str]:
    """``(filename, csv_text)`` of an approved proposal's ordered lines; audit-logged."""
    proposal = get_proposal(db, access.org_id, proposal_id)
    if proposal.status not in (ProposalStatus.APPROVED.value, ProposalStatus.EXPORTED.value):
        raise ConflictError(
            "proposal_not_approved",
            "Only approved proposals can be exported.",
            details={"status": proposal.status},
        )
    products = load_products(db, access.org_id)
    totals = proposal.totals or {}
    currency = totals.get("currency", "")
    buffer = io.StringIO()
    writer = csv.writer(buffer, lineterminator="\r\n")
    writer.writerow(EXPORT_COLUMNS)
    exported = 0
    for line in sorted(proposal_lines(db, access.org_id, proposal.id), key=lambda row: row.sku):
        if line.quantity <= 0:
            continue
        product = products.get(line.sku)
        details = line.details or {}
        # A purchase order must not state a price nobody set: simulated costs leave both money cells blank
        # and the cost_source column says why (PRD: simulated money figures are labelled as simulated).
        cost_source = details.get("cost_source")
        simulated = cost_source != "product"
        unit_cost = details.get("unit_cost")
        unit_cell = (
            None if simulated or unit_cost is None else round(float(unit_cost), EXPORT_UNIT_COST_DECIMALS)
        )
        line_cell = None if simulated or line.expected_cost is None else round(float(line.expected_cost), 2)
        # The MOQ and case pack the quantity was rounded to, not the product values of today.
        rounding = details.get("rounding") or {}
        moq = rounding.get("moq", product.moq if product else None)
        case_pack = rounding.get("case_pack", product.case_pack if product else None)
        writer.writerow(
            [
                csv_cell(line.sku),
                csv_cell(product.description if product else None),
                csv_cell(int(line.quantity)),
                csv_cell(unit_cell),
                csv_cell(line_cell),
                csv_cell(currency),
                csv_cell(line.order_week),
                csv_cell(moq),
                csv_cell(case_pack),
                csv_cell(cost_source),
            ]
        )
        exported += 1
    audit.record(
        db,
        "order_proposal.exported",
        actor=access.actor,
        org_id=access.org_id,
        target_type="order_proposal",
        target_id=proposal.id,
        details={"lines": exported},
    )
    return f"purchase-order-{proposal.id}.csv", buffer.getvalue()


def run_of(db: Session, org_id: uuid.UUID, proposal: OrderProposal) -> ForecastRun:
    return get_run(db, org_id, proposal.forecast_run_id)[0]
