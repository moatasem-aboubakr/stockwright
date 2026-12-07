"""Organisations, members, invitations, audit log and data export."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Annotated, Any

from fastapi import APIRouter, Query, Response, status
from fastapi.responses import FileResponse
from pydantic import BaseModel, EmailStr, StringConstraints

from stockwright.app.api.auth import Password, RecoveryCode, TotpCode
from stockwright.app.api.deps import (
    AdminAccess,
    DbDep,
    NowDep,
    OwnerAccess,
    PlatformDep,
    SettingsDep,
    UserDep,
    ViewerAccess,
)
from stockwright.app.api.jobs import JobView
from stockwright.app.models import OneTimeToken, Organization, Role
from stockwright.app.services import audit, exports, invitations, members, orgs

router = APIRouter(tags=["organizations"])

OrgName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]


class OrgView(BaseModel):
    id: uuid.UUID
    name: str
    slug: str
    plan: str
    created_at: datetime
    role: Role | None = None

    @classmethod
    def of(cls, org: Organization, role: Role | None) -> OrgView:
        return cls(
            id=org.id, name=org.name, slug=org.slug, plan=org.plan, created_at=org.created_at, role=role
        )


class CreateOrgRequest(BaseModel):
    name: OrgName


class UpdateOrgRequest(BaseModel):
    name: OrgName


class DeleteOrgRequest(BaseModel):
    confirm_slug: str
    password: Password
    code: TotpCode | None = None
    recovery_code: RecoveryCode | None = None


class MemberView(BaseModel):
    user_id: uuid.UUID
    email: str
    display_name: str
    role: Role
    joined_at: datetime


class RoleRequest(BaseModel):
    role: Role


class InvitationRequest(BaseModel):
    email: EmailStr
    role: Role


class InvitationView(BaseModel):
    id: uuid.UUID
    email: str
    role: Role
    expires_at: datetime
    created_at: datetime


class AcceptInvitationRequest(BaseModel):
    token: Annotated[str, StringConstraints(min_length=16, max_length=256)]


class AuditEntry(BaseModel):
    id: int
    action: str
    actor_user_id: uuid.UUID | None
    actor_api_key_id: uuid.UUID | None
    target_type: str | None
    target_id: str | None
    ip: str | None
    details: dict[str, Any]
    created_at: datetime


class AuditPage(BaseModel):
    entries: list[AuditEntry]
    next_before: int | None


@router.get("/orgs", response_model=list[OrgView])
def list_orgs(signed_in: UserDep, db: DbDep) -> list[OrgView]:
    return [OrgView.of(org, role) for org, role in orgs.list_user_orgs(db, signed_in.user.id)]


@router.post("/orgs", status_code=status.HTTP_201_CREATED, response_model=OrgView)
def create_org(body: CreateOrgRequest, signed_in: UserDep, db: DbDep) -> OrgView:
    org = orgs.create_org(db, signed_in.user, body.name, actor=signed_in.actor)
    return OrgView.of(org, Role.OWNER)


@router.get("/orgs/{org_id}", response_model=OrgView)
def get_org(access: ViewerAccess, db: DbDep) -> OrgView:
    return OrgView.of(orgs.get_live_org(db, access.org_id), access.role)


@router.patch("/orgs/{org_id}", response_model=OrgView)
def update_org(body: UpdateOrgRequest, access: AdminAccess, db: DbDep) -> OrgView:
    return OrgView.of(orgs.rename_org(db, access, body.name), access.role)


@router.delete("/orgs/{org_id}", status_code=status.HTTP_202_ACCEPTED, response_model=JobView)
def delete_org(
    body: DeleteOrgRequest, access: OwnerAccess, db: DbDep, platform: PlatformDep, now: NowDep
) -> JobView:
    job = orgs.request_deletion(
        db,
        platform,
        access,
        confirm_slug=body.confirm_slug,
        password=body.password,
        code=body.code,
        recovery_code=body.recovery_code,
        now=now,
    )
    return JobView.of(job)


@router.get("/orgs/{org_id}/members", response_model=list[MemberView])
def list_members(access: ViewerAccess, db: DbDep) -> list[MemberView]:
    return [
        MemberView(
            user_id=user.id,
            email=user.email,
            display_name=user.display_name,
            role=Role(m.role),
            joined_at=m.created_at,
        )
        for m, user in members.list_members(db, access.org_id)
    ]


@router.patch("/orgs/{org_id}/members/{user_id}", response_model=RoleRequest)
def change_member_role(user_id: uuid.UUID, body: RoleRequest, access: AdminAccess, db: DbDep) -> RoleRequest:
    membership = members.change_role(db, access, user_id, body.role)
    return RoleRequest(role=Role(membership.role))


@router.delete("/orgs/{org_id}/members/{user_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_member(user_id: uuid.UUID, access: ViewerAccess, db: DbDep) -> None:
    members.remove_member(db, access, user_id)


@router.post("/orgs/{org_id}/invitations", status_code=status.HTTP_201_CREATED, response_model=InvitationView)
def create_invitation(
    body: InvitationRequest, access: AdminAccess, db: DbDep, settings: SettingsDep, now: NowDep
) -> InvitationView:
    invite = invitations.create_invitation(db, settings, access, email=body.email, role=body.role, now=now)
    return _invitation_view(invite)


@router.get("/orgs/{org_id}/invitations", response_model=list[InvitationView])
def list_invitations(access: AdminAccess, db: DbDep, now: NowDep) -> list[InvitationView]:
    return [_invitation_view(i) for i in invitations.list_pending(db, access.org_id, now=now)]


@router.delete("/orgs/{org_id}/invitations/{invitation_id}", status_code=status.HTTP_204_NO_CONTENT)
def revoke_invitation(invitation_id: uuid.UUID, access: AdminAccess, db: DbDep) -> None:
    invitations.revoke_invitation(db, access, invitation_id)


@router.post("/invitations/accept", response_model=OrgView)
def accept_invitation(body: AcceptInvitationRequest, signed_in: UserDep, db: DbDep, now: NowDep) -> OrgView:
    org = invitations.accept_invitation(db, signed_in.principal, token=body.token, now=now)
    return OrgView.of(org, None)


@router.get("/orgs/{org_id}/audit", response_model=AuditPage)
def audit_log(
    access: AdminAccess,
    db: DbDep,
    before: Annotated[int | None, Query(ge=1)] = None,
    limit: Annotated[int, Query(ge=1, le=200)] = 50,
) -> AuditPage:
    rows = audit.list_for_org(db, access.org_id, before_id=before, limit=limit)
    entries = [
        AuditEntry(
            id=r.id,
            action=r.action,
            actor_user_id=r.actor_user_id,
            actor_api_key_id=r.actor_api_key_id,
            target_type=r.target_type,
            target_id=r.target_id,
            ip=str(r.ip) if r.ip is not None else None,
            details=r.details,
            created_at=r.created_at,
        )
        for r in rows
    ]
    return AuditPage(entries=entries, next_before=entries[-1].id if len(entries) == limit else None)


@router.post("/orgs/{org_id}/export", status_code=status.HTTP_202_ACCEPTED, response_model=JobView)
def request_export(access: OwnerAccess, db: DbDep) -> JobView:
    return JobView.of(exports.request_export(db, access))


@router.get(
    "/orgs/{org_id}/exports/{job_id}",
    response_class=FileResponse,
    responses={200: {"content": {"application/zip": {}}}},
)
def download_export(
    job_id: uuid.UUID, access: OwnerAccess, db: DbDep, settings: SettingsDep, now: NowDep
) -> Response:
    path = exports.export_file(db, settings, access, job_id)
    org = orgs.get_live_org(db, access.org_id)
    return FileResponse(
        path, media_type="application/zip", filename=f"stockwright-export-{org.slug}-{now:%Y%m%d}.zip"
    )


def _invitation_view(invite: OneTimeToken) -> InvitationView:
    if invite.email is None or invite.role is None:
        raise ValueError("not an invitation token")
    return InvitationView(
        id=invite.id,
        email=invite.email,
        role=Role(invite.role),
        expires_at=invite.expires_at,
        created_at=invite.created_at,
    )
