"""Organisation API keys (admin and above)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated

from fastapi import APIRouter, status
from pydantic import BaseModel, Field, StringConstraints

from stockwright.app.api.deps import AdminAccess, DbDep, NowDep
from stockwright.app.models import ApiKey, ApiKeyScope
from stockwright.app.services import api_keys

router = APIRouter(tags=["api-keys"])


class ApiKeyView(BaseModel):
    id: uuid.UUID
    name: str
    prefix: str
    scopes: list[ApiKeyScope]
    created_at: datetime
    last_used_at: datetime | None
    revoked_at: datetime | None

    @classmethod
    def of(cls, key: ApiKey) -> ApiKeyView:
        return cls(
            id=key.id,
            name=key.name,
            prefix=key.prefix,
            scopes=[ApiKeyScope(s) for s in key.scopes],
            created_at=key.created_at,
            last_used_at=key.last_used_at,
            revoked_at=key.revoked_at,
        )


class CreatedApiKey(ApiKeyView):
    key: str = Field(description="The full key. It is shown once and cannot be retrieved again.")


class CreateApiKeyRequest(BaseModel):
    name: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    scopes: Annotated[list[ApiKeyScope], Field(min_length=1)]


@router.get("/orgs/{org_id}/api-keys", response_model=list[ApiKeyView])
def list_keys(access: AdminAccess, db: DbDep) -> list[ApiKeyView]:
    return [ApiKeyView.of(k) for k in api_keys.list_keys(db, access.org_id)]


@router.post("/orgs/{org_id}/api-keys", status_code=status.HTTP_201_CREATED, response_model=CreatedApiKey)
def create_key(body: CreateApiKeyRequest, access: AdminAccess, db: DbDep, now: NowDep) -> CreatedApiKey:
    key, plaintext = api_keys.create_key(db, access, name=body.name, scopes=body.scopes, now=now)
    return CreatedApiKey(**ApiKeyView.of(key).model_dump(), key=plaintext)


@router.delete("/orgs/{org_id}/api-keys/{key_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_key(key_id: uuid.UUID, access: AdminAccess, db: DbDep, now: NowDep) -> None:
    api_keys.revoke_key(db, access, key_id, now=now)
