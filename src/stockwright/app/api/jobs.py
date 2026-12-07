"""Job status endpoint (session or API key with the ``read`` scope)."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from stockwright.app.api.deps import DbDep, require_role
from stockwright.app.models import ApiKeyScope, Job, JobStatus, Role
from stockwright.app.services.access import OrgAccess
from stockwright.app.services.jobs import get_org_job

router = APIRouter(tags=["jobs"])


class JobView(BaseModel):
    id: uuid.UUID
    kind: str
    status: JobStatus
    attempts: int
    max_attempts: int
    error: str | None
    result: dict[str, Any] | None
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None

    @classmethod
    def of(cls, job: Job) -> JobView:
        return cls(
            id=job.id,
            kind=job.kind,
            status=JobStatus(job.status),
            attempts=job.attempts,
            max_attempts=job.max_attempts,
            error=job.error,
            result=job.result,
            created_at=job.created_at,
            started_at=job.started_at,
            finished_at=job.finished_at,
        )


ReadAccess = Annotated[OrgAccess, Depends(require_role(Role.VIEWER, api_key_scope=ApiKeyScope.READ))]


@router.get("/orgs/{org_id}/jobs/{job_id}", response_model=JobView)
def get_job(job_id: uuid.UUID, access: ReadAccess, db: DbDep) -> JobView:
    return JobView.of(get_org_job(db, access.org_id, job_id))
