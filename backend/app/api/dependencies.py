from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

import jwt
from fastapi import Depends, Header, HTTPException, Path, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core import roles
from app.core.portal_tokens import hash_portal_token
from app.core.security import decode_token
from app.db.session import get_db
from app.models import Invoice, Membership, PortalToken, User

bearer = HTTPBearer(auto_error=False)
DB = Annotated[Session, Depends(get_db)]

# Phase 4 names for the shared role groups in app.core.roles.
APPROVER_ROLES = roles.MANAGE
MANAGER_ROLES = roles.FINANCE
MEMBER_ROLES = roles.WRITE


def current_principal(credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)]) -> dict:
    if not credentials:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials",
                            headers={"WWW-Authenticate": "Bearer"})
    try:
        return decode_token(credentials.credentials)
    except (jwt.InvalidTokenError, ValueError):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid credentials",
                            headers={"WWW-Authenticate": "Bearer"})


def require_roles(*roles: str):
    def authorize(principal: Annotated[dict, Depends(current_principal)]) -> dict:
        if not set(roles).issubset(set(principal.get("roles", []))):
            raise HTTPException(status_code=403, detail="Forbidden")
        return principal
    return authorize


def current_user(principal: Annotated[dict, Depends(current_principal)], db: DB) -> User:
    """Resolve the token subject against the database so deactivated users lose access."""
    try:
        user_id = UUID(principal["sub"])
    except (KeyError, ValueError):
        raise HTTPException(status_code=401, detail="Invalid credentials")
    user = db.get(User, user_id)
    if user is None or not user.is_active:
        raise HTTPException(status_code=401, detail="Invalid credentials")
    return user


CurrentUser = Annotated[User, Depends(current_user)]


@dataclass(frozen=True)
class OrgContext:
    user: User
    membership: Membership
    organization_id: UUID

    @property
    def role(self) -> str:
        return self.membership.role

    @property
    def user_id(self) -> UUID:
        return self.user.id


def org_member(*roles: str):
    """Verify active membership of the path organization in the database, then the role.

    The organization ID from the URL is never trusted on its own: non-members get 404 so
    organization existence is not disclosed.
    """
    def resolve(org_id: Annotated[UUID, Path()], user: CurrentUser, db: DB) -> OrgContext:
        membership = db.scalar(select(Membership).where(Membership.organization_id == org_id,
                                                        Membership.user_id == user.id,
                                                        Membership.is_active.is_(True)))
        if membership is None:
            raise HTTPException(status_code=404, detail="Organization not found")
        if roles and membership.role not in roles:
            raise HTTPException(status_code=403, detail="Insufficient role for this action")
        return OrgContext(user=user, membership=membership, organization_id=org_id)
    return resolve


# Phase 4 routers use this name for the staff context.
StaffContext = OrgContext


@dataclass(frozen=True)
class PortalContext:
    organization_id: UUID
    customer_id: UUID
    invoice_id: UUID
    token_id: UUID


def portal_access(invoice_id: Annotated[UUID, Path()], db: DB,
                  x_portal_token: Annotated[str | None, Header()] = None) -> PortalContext:
    """Portal token in the X-Portal-Token header (never in URLs).

    Invoice-scoped tokens reach only their invoice; customer-scoped tokens reach that
    customer's non-draft receivable invoices.
    """
    if not x_portal_token or len(x_portal_token) > 200:
        raise HTTPException(status_code=401, detail="Invalid or expired portal link")
    token = db.scalar(select(PortalToken)
                      .where(PortalToken.token_hash == hash_portal_token(x_portal_token)))
    now = datetime.now(UTC)
    if token is None or token.revoked_at is not None or token.expires_at <= now:
        raise HTTPException(status_code=401, detail="Invalid or expired portal link")
    if token.invoice_id is not None and token.invoice_id != invoice_id:
        raise HTTPException(status_code=404, detail="Invoice not found")
    invoice = db.scalar(select(Invoice).where(Invoice.organization_id == token.organization_id,
                                              Invoice.id == invoice_id,
                                              Invoice.customer_id == token.customer_id,
                                              Invoice.kind == "receivable"))
    if invoice is None or invoice.status == "draft":
        raise HTTPException(status_code=404, detail="Invoice not found")
    return PortalContext(organization_id=token.organization_id, customer_id=token.customer_id,
                         invoice_id=invoice_id, token_id=token.id)


@dataclass(frozen=True)
class PortalCustomerContext:
    """Portal session not bound to a path invoice; invoice_id is the token's scope, if any."""
    token_id: UUID
    organization_id: UUID
    customer_id: UUID
    invoice_id: UUID | None


def portal_customer(db: DB, x_portal_token: Annotated[str | None, Header()] = None
                    ) -> PortalCustomerContext:
    """Portal token in the X-Portal-Token header (never in URLs)."""
    from app.services import portal
    try:
        token = portal.authenticate(db, x_portal_token or "")
    except portal.PortalError:
        raise HTTPException(status_code=401, detail="Invalid or expired portal link")
    db.commit()  # persists last_used_at
    return PortalCustomerContext(token_id=token.id, organization_id=token.organization_id,
                                 customer_id=token.customer_id, invoice_id=token.invoice_id)
