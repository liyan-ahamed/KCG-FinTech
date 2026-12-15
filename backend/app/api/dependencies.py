from collections.abc import Iterator
from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

import jwt
from fastapi import Depends, HTTPException, Path, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import decode_token

bearer = HTTPBearer(auto_error=False)

APPROVER_ROLES = ("owner", "admin")
MANAGER_ROLES = ("owner", "admin", "accountant")
MEMBER_ROLES = ("owner", "admin", "accountant", "staff")


def current_principal(credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]) -> dict:
    if not credentials:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")
    try:
        return decode_token(credentials.credentials)
    except (jwt.InvalidTokenError, ValueError):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials")


def require_roles(*roles: str):
    def authorize(principal: Annotated[dict, Depends(current_principal)]) -> dict:
        if not set(roles).issubset(set(principal.get("roles", []))):
            raise HTTPException(status_code=403, detail="Forbidden")
        return principal
    return authorize


def get_db() -> Iterator[Session]:
    """Request-scoped session. Routes commit explicitly; anything uncommitted rolls back."""
    from app.db.session import get_engine
    session = Session(get_engine(), expire_on_commit=False)
    try:
        yield session
    finally:
        session.close()


DB = Annotated[Session, Depends(get_db)]


@dataclass(frozen=True)
class StaffContext:
    user_id: UUID
    organization_id: UUID
    role: str


def org_member(*roles: str):
    """Authorize by active membership stored in the database; JWT role claims are ignored."""
    allowed = set(roles or MEMBER_ROLES)

    def authorize(org_id: Annotated[UUID, Path()],
                  principal: Annotated[dict, Depends(current_principal)], db: DB) -> StaffContext:
        from app.models import Membership, User
        try:
            user_id = UUID(str(principal["sub"]))
        except (KeyError, ValueError):
            raise HTTPException(status_code=401, detail="Invalid credentials")
        row = db.execute(select(Membership.role).join(User, User.id == Membership.user_id)
                         .where(Membership.organization_id == org_id,
                                Membership.user_id == user_id, User.is_active.is_(True))).first()
        if row is None:
            # Do not reveal whether the organization exists.
            raise HTTPException(status_code=404, detail="Organization not found")
        if row.role not in allowed:
            raise HTTPException(status_code=403, detail="Forbidden")
        return StaffContext(user_id=user_id, organization_id=org_id, role=row.role)
    return authorize


@dataclass(frozen=True)
class PortalContext:
    token_id: UUID
    organization_id: UUID
    customer_id: UUID
    invoice_id: UUID | None


def portal_customer(credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
                    db: DB) -> PortalContext:
    from app.services.portal import authenticate_portal_token
    if not credentials:
        raise HTTPException(status_code=401, detail="Invalid portal token")
    token = authenticate_portal_token(db, credentials.credentials)
    if token is None:
        raise HTTPException(status_code=401, detail="Invalid portal token")
    db.commit()  # persists last_used_at
    return PortalContext(token_id=token.id, organization_id=token.organization_id,
                         customer_id=token.customer_id, invoice_id=token.invoice_id)
