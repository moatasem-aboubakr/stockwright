"""Order proposal endpoints (ARCHITECTURE §5 Orders): create from the latest forecast, list, read with lines,
approve or reject (admins; not the creator unless no other admin or owner could decide), export approved
proposals as formula-safe CSV."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Any

from fastapi import APIRouter, Query, Response, status
from pydantic import BaseModel, ConfigDict

from stockwright.app.api.deps import AdminAccess, AnalystAccess, DbDep, NowDep, PlatformDep
from stockwright.app.api.product_deps import Limit, Offset, Page, ReadAccess
from stockwright.app.models import OrderProposal, ProposalStatus
from stockwright.app.services import orders

router = APIRouter(tags=["orders"])


class ProposalRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    forecast_run_id: uuid.UUID | None = None


class ProposalView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    forecast_run_id: uuid.UUID
    status: ProposalStatus
    created_by: uuid.UUID | None
    decided_by: uuid.UUID | None
    decided_at: datetime | None
    totals: dict[str, Any] | None
    created_at: datetime


class ProposalLineView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    sku: str
    quantity: float
    order_week: date
    order_up_to: float
    inventory_position: float
    expected_fill_rate: float | None
    expected_cost: float | None
    details: dict[str, Any] | None


class ProposalDetail(ProposalView):
    lines: list[ProposalLineView]


def _detail(db: DbDep, org_id: uuid.UUID, proposal: OrderProposal) -> ProposalDetail:
    db.flush()
    db.refresh(proposal)
    lines = [ProposalLineView.model_validate(line) for line in orders.proposal_lines(db, org_id, proposal.id)]
    return ProposalDetail(**ProposalView.model_validate(proposal).model_dump(), lines=lines)


@router.post(
    "/orgs/{org_id}/order-proposals", response_model=ProposalDetail, status_code=status.HTTP_201_CREATED
)
def create_proposal(
    access: AnalystAccess,
    db: DbDep,
    platform: PlatformDep,
    now: NowDep,
    body: ProposalRequest | None = None,
) -> ProposalDetail:
    proposal = orders.create_proposal(
        db,
        platform.settings,
        platform.limiter,
        access,
        run_id=body.forecast_run_id if body else None,
        now=now,
    )
    return _detail(db, access.org_id, proposal)


@router.get("/orgs/{org_id}/order-proposals", response_model=Page[ProposalView])
def list_proposals(
    access: ReadAccess,
    db: DbDep,
    status_filter: Annotated[ProposalStatus | None, Query(alias="status")] = None,
    offset: Offset = 0,
    limit: Limit = 50,
) -> Page[ProposalView]:
    rows, total = orders.list_proposals(db, access.org_id, status=status_filter, offset=offset, limit=limit)
    return Page[ProposalView](
        items=[ProposalView.model_validate(r) for r in rows], total=total, offset=offset, limit=limit
    )


@router.get("/orgs/{org_id}/order-proposals/{proposal_id}", response_model=ProposalDetail)
def get_proposal(proposal_id: uuid.UUID, access: ReadAccess, db: DbDep) -> ProposalDetail:
    return _detail(db, access.org_id, orders.get_proposal(db, access.org_id, proposal_id))


@router.post("/orgs/{org_id}/order-proposals/{proposal_id}/approve", response_model=ProposalView)
def approve(proposal_id: uuid.UUID, access: AdminAccess, db: DbDep, now: NowDep) -> ProposalView:
    return ProposalView.model_validate(orders.decide(db, access, proposal_id, approve=True, now=now))


@router.post("/orgs/{org_id}/order-proposals/{proposal_id}/reject", response_model=ProposalView)
def reject(proposal_id: uuid.UUID, access: AdminAccess, db: DbDep, now: NowDep) -> ProposalView:
    return ProposalView.model_validate(orders.decide(db, access, proposal_id, approve=False, now=now))


@router.get(
    "/orgs/{org_id}/order-proposals/{proposal_id}/export.csv",
    response_class=Response,
    responses={200: {"content": {"text/csv": {"schema": {"type": "string"}}}}},
)
def export_csv(proposal_id: uuid.UUID, access: ReadAccess, db: DbDep) -> Response:
    filename, content = orders.export_csv(db, access, proposal_id)
    return Response(
        content=content.encode(),
        media_type="text/csv; charset=utf-8",
        headers={"Content-Disposition": f'attachment; filename="{filename}"'},
    )
