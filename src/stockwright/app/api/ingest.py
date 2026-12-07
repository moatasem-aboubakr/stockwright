"""Programmatic ingest (ARCHITECTURE §5 Ingest; ADR-0007): ``POST /ingest/orders`` with an API key holding the
``ingest:write`` scope. The body is the CSV itself (``text/csv``), optionally gzip-compressed; it goes through
exactly the same checks, storage, rate limit and ingest job as a browser upload."""

from __future__ import annotations

import uuid
from datetime import UTC
from typing import Annotated

from fastapi import APIRouter, Depends, Query, Request, Response, status

from stockwright.app.api.data import UploadView, ingest_job_id, upload_view
from stockwright.app.api.deps import ClientIpDep, DbDep, NowDep, PlatformDep
from stockwright.app.errors import ForbiddenError, UnauthorizedError
from stockwright.app.models import ApiKeyScope, UploadKind
from stockwright.app.services import api_keys, uploads
from stockwright.app.services.access import OrgAccess, Principal

router = APIRouter(tags=["ingest"])


def ingest_access(request: Request, db: DbDep, ip: ClientIpDep, now: NowDep) -> OrgAccess:
    """API keys only: the organisation is the key's own."""
    header = request.headers.get("authorization")
    if header is None:
        raise UnauthorizedError(
            "api_key_required", "This endpoint requires an API key (Authorization: Bearer)."
        )
    scheme, _, credentials = header.partition(" ")
    if scheme.lower() != "bearer" or not credentials.strip():
        raise UnauthorizedError("invalid_api_key", "Malformed Authorization header.")
    key = api_keys.authenticate(db, credentials.strip(), now=now)
    if key is None:
        raise UnauthorizedError("invalid_api_key", "The API key is invalid or revoked.")
    if ApiKeyScope.INGEST_WRITE.value not in key.scopes:
        raise ForbiddenError("insufficient_scope", "This API key lacks the 'ingest:write' scope.")
    return OrgAccess(
        org_id=key.org_id, role=None, principal=Principal(user=None, session=None, api_key=key, ip=ip)
    )


async def raw_body(request: Request) -> bytes:
    return await request.body()


IngestAccess = Annotated[OrgAccess, Depends(ingest_access)]
Body = Annotated[bytes, Depends(raw_body)]


@router.post(
    "/ingest/orders",
    response_model=UploadView,
    status_code=status.HTTP_201_CREATED,
    responses={200: {"description": "The same file was already ingested (idempotent)", "model": UploadView}},
    openapi_extra={
        "requestBody": {
            "required": True,
            "content": {
                "text/csv": {"schema": {"type": "string"}},
                "application/gzip": {"schema": {"type": "string", "format": "binary"}},
            },
        }
    },
)
def ingest_orders(
    *,
    access: IngestAccess,
    db: DbDep,
    platform: PlatformDep,
    now: NowDep,
    response: Response,
    body: Body,
    filename: Annotated[str | None, Query(max_length=200)] = None,
) -> UploadView:
    suffix = ".csv.gz" if body[:2] == b"\x1f\x8b" else ".csv"
    default = f"api-ingest-{now.astimezone(UTC):%Y%m%dT%H%M%SZ}{suffix}"
    name = uploads.clean_filename(filename, fallback=default) if filename else default
    upload, created = uploads.create_upload(
        db, platform, access, kind=UploadKind.ORDERS, filename=name, data=body, via="api"
    )
    if not created:
        response.status_code = status.HTTP_200_OK
    job_id: uuid.UUID | None = ingest_job_id(db, access.org_id, upload.id)
    return upload_view(upload, job_id)
