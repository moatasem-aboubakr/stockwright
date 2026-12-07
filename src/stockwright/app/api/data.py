"""Data endpoints (ARCHITECTURE §5 Data): uploads and their quarantine, catalogue, products and supply
settings."""

from __future__ import annotations

import uuid
from datetime import date, datetime
from typing import Annotated, Any, Self

from fastapi import APIRouter, File, Form, Query, Response, UploadFile, status
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, model_validator
from sqlalchemy import select

from stockwright.app.api.deps import AdminAccess, AnalystAccess, DbDep, PlatformDep, SettingsDep
from stockwright.app.api.product_deps import Limit, Offset, Page, ReadAccess
from stockwright.app.models import Job, QuarantineReason, Upload, UploadKind, UploadStatus
from stockwright.app.services import catalog, supply, uploads
from stockwright.app.services.panel import supply_settings

router = APIRouter(tags=["data"])


class UploadView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: uuid.UUID
    kind: UploadKind
    filename: str
    sha256: str
    size_bytes: int
    status: UploadStatus
    rows_total: int | None
    rows_accepted: int
    rows_quarantined: int
    report: dict[str, Any] | None
    created_at: datetime
    updated_at: datetime
    job_id: uuid.UUID | None = None


class QuarantineRowView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    row_number: int
    reason_code: QuarantineReason
    raw: dict[str, Any]


class HistoryPoint(BaseModel):
    week: date
    quantity: float
    mean_price: float | None
    closed: bool


class InventoryPoint(BaseModel):
    as_of: date
    on_hand: float
    on_order: float


class CatalogItem(BaseModel):
    sku: str
    description: str | None
    active: bool
    unit_cost: float | None
    unit_price: float | None
    moq: int
    case_pack: int
    lead_time_mean_weeks: float | None
    lead_time_cv: float | None
    weeks: int | None
    nonzero_weeks: int | None
    total_units: float | None
    first_week: date | None
    last_sale_week: date | None
    mean_recent: float | None = Field(description="Mean weekly demand over the last 8 weeks of the panel")
    adi: float | None
    cv2: float | None
    cls: str | None = Field(description="Syntetos-Boylan demand class over the whole history")
    quarantined_rows: int
    inventory_as_of: date | None
    on_hand: float | None
    on_order: float | None
    quality_flags: list[str]


class CatalogSku(CatalogItem):
    history: list[HistoryPoint]
    inventory: list[InventoryPoint]


class ProductPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    description: Annotated[str, StringConstraints(strip_whitespace=True, max_length=500)] | None = None
    unit_cost: float | None = Field(default=None, gt=0, le=1e9)
    unit_price: float | None = Field(default=None, gt=0, le=1e9)
    moq: int | None = Field(default=None, ge=1, le=1_000_000)
    case_pack: int | None = Field(default=None, ge=1, le=1_000_000)
    lead_time_mean_weeks: float | None = Field(default=None, gt=0, le=52)
    lead_time_cv: float | None = Field(default=None, ge=0, le=3)
    active: bool | None = None

    @model_validator(mode="after")
    def _required_values(self) -> Self:
        for name in ("moq", "case_pack", "active"):
            if name in self.model_fields_set and getattr(self, name) is None:
                raise ValueError(f"{name} cannot be null")
        return self


class ProductView(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    sku: str
    description: str | None
    unit_cost: float | None
    unit_price: float | None
    moq: int
    case_pack: int
    lead_time_mean_weeks: float | None
    lead_time_cv: float | None
    active: bool


class SupplySettingsBody(BaseModel):
    model_config = ConfigDict(extra="forbid")

    review_period_weeks: int = Field(ge=1, le=52)
    service_level: float = Field(ge=0.5, le=0.995)
    holding_cost_rate: float = Field(ge=0, le=2)
    default_lead_time_mean_weeks: float = Field(gt=0, le=52)
    default_lead_time_cv: float = Field(ge=0, le=3)
    budget_cap: float | None = Field(gt=0, le=1e12)
    currency: Annotated[str, StringConstraints(pattern=r"^[A-Z]{3}$")]
    rule_cover_weeks: int = Field(ge=1, le=52)
    rule_lookback_weeks: int = Field(ge=1, le=52)


class SupplySettingsView(SupplySettingsBody):
    model_config = ConfigDict(extra="ignore")

    updated_at: datetime | None


def upload_view(upload: Upload, job_id: uuid.UUID | None = None) -> UploadView:
    view = UploadView.model_validate(upload)
    view.job_id = job_id
    return view


def ingest_job_id(db: DbDep, org_id: uuid.UUID, upload_id: uuid.UUID) -> uuid.UUID | None:
    """The upload's most recent ingest job (a rejected upload sent again is ingested by a new job)."""
    return db.scalars(
        select(Job.id)
        .where(uploads.ingest_jobs_filter(org_id, upload_id))
        .order_by(Job.created_at.desc(), Job.id)
        .limit(1)
    ).first()


@router.post(
    "/orgs/{org_id}/uploads",
    response_model=UploadView,
    status_code=status.HTTP_201_CREATED,
    responses={200: {"description": "The same file was already uploaded (idempotent)", "model": UploadView}},
)
def create_upload(
    *,
    access: AnalystAccess,
    db: DbDep,
    platform: PlatformDep,
    response: Response,
    file: Annotated[UploadFile, File(description="CSV (UTF-8) or gzip-compressed CSV")],
    kind: Annotated[UploadKind, Form()],
) -> UploadView:
    data = file.file.read(platform.settings.max_upload_bytes + 1)
    upload, created = uploads.create_upload(
        db,
        platform,
        access,
        kind=kind,
        filename=uploads.clean_filename(file.filename),
        data=data,
    )
    if not created:
        response.status_code = status.HTTP_200_OK
    return upload_view(upload, ingest_job_id(db, access.org_id, upload.id))


@router.get("/orgs/{org_id}/uploads", response_model=Page[UploadView])
def list_uploads(access: ReadAccess, db: DbDep, offset: Offset = 0, limit: Limit = 50) -> Page[UploadView]:
    rows, total = uploads.list_uploads(db, access.org_id, offset=offset, limit=limit)
    return Page[UploadView](items=[upload_view(r) for r in rows], total=total, offset=offset, limit=limit)


@router.get("/orgs/{org_id}/uploads/{upload_id}", response_model=UploadView)
def get_upload(upload_id: uuid.UUID, access: ReadAccess, db: DbDep) -> UploadView:
    upload = uploads.get_upload(db, access.org_id, upload_id)
    return upload_view(upload, ingest_job_id(db, access.org_id, upload.id))


@router.get("/orgs/{org_id}/uploads/{upload_id}/quarantine", response_model=Page[QuarantineRowView])
def quarantine(
    *,
    upload_id: uuid.UUID,
    access: ReadAccess,
    db: DbDep,
    reason: QuarantineReason | None = None,
    offset: Offset = 0,
    limit: Limit = 50,
) -> Page[QuarantineRowView]:
    rows, total = uploads.quarantine_page(
        db, access.org_id, upload_id, reason=reason.value if reason else None, offset=offset, limit=limit
    )
    return Page[QuarantineRowView](
        items=[QuarantineRowView.model_validate(r) for r in rows], total=total, offset=offset, limit=limit
    )


@router.get("/orgs/{org_id}/catalog", response_model=Page[CatalogItem])
def list_catalog(
    *,
    access: ReadAccess,
    db: DbDep,
    settings: SettingsDep,
    q: Annotated[str | None, Query(max_length=100)] = None,
    cls: Annotated[str | None, Query(pattern="^(smooth|erratic|intermittent|lumpy)$")] = None,
    sort: Annotated[str, Query(pattern="^-?(sku|total|recent)$")] = "sku",
    offset: Offset = 0,
    limit: Limit = 50,
) -> Page[CatalogItem]:
    page = catalog.list_catalog(
        db, settings, access.org_id, query=q, demand_class=cls, sort=sort, offset=offset, limit=limit
    )
    return Page[CatalogItem](
        items=[CatalogItem.model_validate(i) for i in page.items],
        total=page.total,
        offset=offset,
        limit=limit,
    )


@router.get("/orgs/{org_id}/catalog/{sku:path}", response_model=CatalogSku)
def catalog_sku(sku: str, access: ReadAccess, db: DbDep, settings: SettingsDep) -> CatalogSku:
    return CatalogSku.model_validate(catalog.sku_detail(db, settings, access.org_id, sku))


@router.patch("/orgs/{org_id}/products/{sku:path}", response_model=ProductView)
def patch_product(sku: str, body: ProductPatch, access: AnalystAccess, db: DbDep) -> ProductView:
    product = catalog.update_product(db, access, sku, body.model_dump(exclude_unset=True))
    return ProductView.model_validate(product)


@router.get("/orgs/{org_id}/settings/supply", response_model=SupplySettingsView)
def get_supply_settings(access: ReadAccess, db: DbDep) -> SupplySettingsView:
    return SupplySettingsView.model_validate(supply.as_dict(supply_settings(db, access.org_id)))


@router.put("/orgs/{org_id}/settings/supply", response_model=SupplySettingsView)
def put_supply_settings(body: SupplySettingsBody, access: AdminAccess, db: DbDep) -> SupplySettingsView:
    row = supply.replace_settings(db, access, body.model_dump())
    return SupplySettingsView.model_validate(supply.as_dict(row))
