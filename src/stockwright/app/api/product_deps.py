"""Dependencies shared by the product routers: role/scope access aliases and paging parameters.

Read endpoints accept API keys with the ``read`` scope (ARCHITECTURE §7, "read endpoints listed as API-key
capable"); every endpoint that changes state requires a signed-in member with the role of §5.1.
"""

from __future__ import annotations

from typing import Annotated

from fastapi import Depends, Query
from pydantic import BaseModel

from stockwright.app.api.deps import require_role
from stockwright.app.models import ApiKeyScope, Role
from stockwright.app.services.access import OrgAccess

ReadAccess = Annotated[OrgAccess, Depends(require_role(Role.VIEWER, api_key_scope=ApiKeyScope.READ))]
Offset = Annotated[int, Query(ge=0, le=10_000_000)]
Limit = Annotated[int, Query(ge=1, le=200)]


class Page[T](BaseModel):
    items: list[T]
    total: int
    offset: int
    limit: int
