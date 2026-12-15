from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, Response, status
from sqlalchemy import func, select

from app.api.dependencies import DB, CurrentUser, OrgContext, org_member
from app.api.pagination import DEFAULT_LIMIT, MAX_LIMIT, paginate
from app.core import roles
from app.models import AuditLog, Membership, Organization, User
from app.schemas.business import (
    AuditLogResponse,
    MembershipCreate,
    MembershipResponse,
    MembershipUpdate,
    OrganizationCreate,
    OrganizationResponse,
    OrganizationUpdate,
    Page,
)
from app.services import audit

router = APIRouter(prefix="/organizations", tags=["organizations"])
ORG_FIELDS = ("name", "slug")
MEMBER_FIELDS = ("user_id", "role", "is_active")


def _org_out(org: Organization, role: str | None) -> dict:
    return {**OrganizationResponse.model_validate(org).model_dump(), "role": role}


def _member_out(membership: Membership, user: User) -> dict:
    return {**{f: getattr(membership, f) for f in ("id", "created_at", "organization_id",
                                                   "user_id", "role", "is_active")},
            "email": user.email, "full_name": user.full_name}


def _slug_taken(db, slug: str, exclude: UUID | None = None) -> bool:
    stmt = select(Organization.id).where(Organization.slug == slug)
    if exclude:
        stmt = stmt.where(Organization.id != exclude)
    return db.scalar(stmt) is not None


@router.post("", response_model=OrganizationResponse, status_code=status.HTTP_201_CREATED)
def create_organization(body: OrganizationCreate, user: CurrentUser, db: DB):
    if _slug_taken(db, body.slug):
        raise HTTPException(status_code=409, detail="Organization slug is already in use")
    org = Organization(name=body.name.strip(), slug=body.slug)
    db.add(org)
    db.flush()
    membership = Membership(organization_id=org.id, user_id=user.id, role=roles.OWNER)
    db.add(membership)
    db.flush()
    audit.record(db, action="organization.created", entity_type="organization", entity_id=org.id,
                 organization_id=org.id, actor_id=user.id, after=audit.snapshot(org, ORG_FIELDS))
    audit.record(db, action="membership.created", entity_type="membership",
                 entity_id=membership.id, organization_id=org.id, actor_id=user.id,
                 after=audit.snapshot(membership, MEMBER_FIELDS))
    db.commit()
    return _org_out(org, roles.OWNER)


@router.get("", response_model=Page[OrganizationResponse])
def list_organizations(user: CurrentUser, db: DB):
    rows = db.execute(select(Organization, Membership.role)
                      .join(Membership, Membership.organization_id == Organization.id)
                      .where(Membership.user_id == user.id, Membership.is_active.is_(True))
                      .order_by(Organization.name))
    return {"items": [_org_out(org, role) for org, role in rows], "next_cursor": None}


@router.get("/{org_id}", response_model=OrganizationResponse)
def get_organization(ctx: Annotated[OrgContext, Depends(org_member(*roles.READ))], db: DB):
    return _org_out(db.get(Organization, ctx.organization_id), ctx.role)


@router.patch("/{org_id}", response_model=OrganizationResponse)
def update_organization(body: OrganizationUpdate,
                        ctx: Annotated[OrgContext, Depends(org_member(*roles.MANAGE))], db: DB):
    org = db.get(Organization, ctx.organization_id, with_for_update=True)
    before = audit.snapshot(org, ORG_FIELDS)
    changes = body.model_dump(exclude_unset=True, exclude_none=True)
    if "slug" in changes and _slug_taken(db, changes["slug"], exclude=org.id):
        raise HTTPException(status_code=409, detail="Organization slug is already in use")
    for field, value in changes.items():
        setattr(org, field, value.strip() if field == "name" else value)
    db.flush()
    audit.record(db, action="organization.updated", entity_type="organization", entity_id=org.id,
                 organization_id=org.id, actor_id=ctx.user.id, before=before,
                 after=audit.snapshot(org, ORG_FIELDS))
    db.commit()
    return _org_out(org, ctx.role)


# Memberships ---------------------------------------------------------------------------------

def _active_owner_count(db, org_id: UUID) -> int:
    return db.scalar(select(func.count()).select_from(Membership)
                     .where(Membership.organization_id == org_id, Membership.role == roles.OWNER,
                            Membership.is_active.is_(True)))


def _get_membership(db, ctx: OrgContext, membership_id: UUID) -> Membership:
    membership = db.scalar(select(Membership).where(Membership.organization_id == ctx.organization_id,
                                                    Membership.id == membership_id)
                           .with_for_update())
    if membership is None:
        raise HTTPException(status_code=404, detail="Membership not found")
    return membership


def _guard_owner_change(ctx: OrgContext, current_role: str | None, new_role: str | None) -> None:
    if roles.OWNER in (current_role, new_role) and ctx.role != roles.OWNER:
        raise HTTPException(status_code=403, detail="Only an owner can grant or change owner access")


@router.get("/{org_id}/memberships", response_model=Page[MembershipResponse])
def list_memberships(ctx: Annotated[OrgContext, Depends(org_member(*roles.READ))], db: DB,
                     include_inactive: bool = False):
    stmt = (select(Membership, User).join(User, User.id == Membership.user_id)
            .where(Membership.organization_id == ctx.organization_id).order_by(User.email))
    if not include_inactive:
        stmt = stmt.where(Membership.is_active.is_(True))
    return {"items": [_member_out(m, u) for m, u in db.execute(stmt)], "next_cursor": None}


@router.post("/{org_id}/memberships", response_model=MembershipResponse,
             status_code=status.HTTP_201_CREATED)
def add_membership(body: MembershipCreate,
                   ctx: Annotated[OrgContext, Depends(org_member(*roles.MANAGE))], db: DB):
    _guard_owner_change(ctx, None, body.role)
    user = (db.get(User, body.user_id) if body.user_id
            else db.scalar(select(User).where(User.email == body.email)))
    if user is None or not user.is_active:
        raise HTTPException(status_code=404, detail="User not found; they must register first")
    membership = db.scalar(select(Membership).where(Membership.organization_id == ctx.organization_id,
                                                    Membership.user_id == user.id)
                           .with_for_update())
    before = None
    if membership is not None:
        if membership.is_active:
            raise HTTPException(status_code=409, detail="User is already a member")
        before = audit.snapshot(membership, MEMBER_FIELDS)
        membership.is_active, membership.role = True, body.role
    else:
        membership = Membership(organization_id=ctx.organization_id, user_id=user.id,
                                role=body.role)
        db.add(membership)
    db.flush()
    audit.record(db, action="membership.created" if before is None else "membership.reactivated",
                 entity_type="membership", entity_id=membership.id,
                 organization_id=ctx.organization_id, actor_id=ctx.user.id, before=before,
                 after=audit.snapshot(membership, MEMBER_FIELDS))
    db.commit()
    return _member_out(membership, user)


@router.patch("/{org_id}/memberships/{membership_id}", response_model=MembershipResponse)
def update_membership(membership_id: UUID, body: MembershipUpdate,
                      ctx: Annotated[OrgContext, Depends(org_member(*roles.MANAGE))], db: DB):
    membership = _get_membership(db, ctx, membership_id)
    if not membership.is_active:
        raise HTTPException(status_code=409, detail="Membership is inactive")
    _guard_owner_change(ctx, membership.role, body.role)
    if (membership.role == roles.OWNER and body.role != roles.OWNER
            and _active_owner_count(db, ctx.organization_id) <= 1):
        raise HTTPException(status_code=409, detail="An organization must keep at least one owner")
    before = audit.snapshot(membership, MEMBER_FIELDS)
    membership.role = body.role
    db.flush()
    audit.record(db, action="membership.role_changed", entity_type="membership",
                 entity_id=membership.id, organization_id=ctx.organization_id,
                 actor_id=ctx.user.id, before=before, after=audit.snapshot(membership, MEMBER_FIELDS))
    db.commit()
    return _member_out(membership, db.get(User, membership.user_id))


@router.delete("/{org_id}/memberships/{membership_id}", status_code=status.HTTP_204_NO_CONTENT)
def remove_membership(membership_id: UUID,
                      ctx: Annotated[OrgContext, Depends(org_member(*roles.MANAGE))], db: DB):
    membership = _get_membership(db, ctx, membership_id)
    if not membership.is_active:
        return Response(status_code=status.HTTP_204_NO_CONTENT)
    _guard_owner_change(ctx, membership.role, None)
    if membership.role == roles.OWNER and _active_owner_count(db, ctx.organization_id) <= 1:
        raise HTTPException(status_code=409, detail="An organization must keep at least one owner")
    before = audit.snapshot(membership, MEMBER_FIELDS)
    membership.is_active = False
    db.flush()
    audit.record(db, action="membership.removed", entity_type="membership",
                 entity_id=membership.id, organization_id=ctx.organization_id,
                 actor_id=ctx.user.id, before=before, after=audit.snapshot(membership, MEMBER_FIELDS))
    db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# Audit log -----------------------------------------------------------------------------------

@router.get("/{org_id}/audit-logs", response_model=Page[AuditLogResponse])
def list_audit_logs(ctx: Annotated[OrgContext, Depends(org_member(*roles.AUDIT_READ))], db: DB,
                    entity_type: str | None = None, entity_id: UUID | None = None,
                    action: str | None = None,
                    limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
                    cursor: str | None = None):
    stmt = select(AuditLog).where(AuditLog.organization_id == ctx.organization_id)
    if entity_type:
        stmt = stmt.where(AuditLog.entity_type == entity_type)
    if entity_id:
        stmt = stmt.where(AuditLog.entity_id == entity_id)
    if action:
        stmt = stmt.where(AuditLog.action == action)
    rows, next_cursor = paginate(db, stmt, AuditLog, limit, cursor)
    return {"items": [r[0] for r in rows], "next_cursor": next_cursor}
