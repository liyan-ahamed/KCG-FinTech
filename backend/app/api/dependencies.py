from typing import Annotated

import jwt
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer

from app.core.security import decode_token

bearer = HTTPBearer(auto_error=False)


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


# --- Phase 3: database-enforced tenant membership and portal access -----------------------

from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from fastapi import Header, Path
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.portal_tokens import hash_portal_token
from app.db.session import get_db
from app.models import Invoice, Membership, PortalToken, User

ALL_ROLES = ("owner", "admin", "accountant", "staff")


@dataclass(frozen=True)
class OrgContext:
    organization_id: UUID
    user_id: UUID
    role: str


def org_member(*allowed_roles: str):
    """Require an active user with a membership row in the path organization.

    JWT role claims are ignored for authorization; the membership table decides.
    """
    allowed = set(allowed_roles or ALL_ROLES)

    def dependency(org_id: Annotated[UUID, Path()],
                   principal: Annotated[dict, Depends(current_principal)],
                   db: Annotated[Session, Depends(get_db)]) -> OrgContext:
        try:
            user_id = UUID(str(principal.get("sub")))
        except ValueError:
            raise HTTPException(status_code=401, detail="Invalid credentials")
        row = db.execute(select(Membership.role).join(User, User.id == Membership.user_id)
                         .where(Membership.organization_id == org_id,
                                Membership.user_id == user_id, User.is_active.is_(True))).first()
        if row is None:
            # Same response whether the organization exists or not.
            raise HTTPException(status_code=404, detail="Organization not found")
        if row.role not in allowed:
            raise HTTPException(status_code=403, detail="Forbidden")
        return OrgContext(organization_id=org_id, user_id=user_id, role=row.role)

    return dependency


@dataclass(frozen=True)
class PortalContext:
    organization_id: UUID
    customer_id: UUID
    invoice_id: UUID
    token_id: UUID


def portal_access(invoice_id: Annotated[UUID, Path()],
                  db: Annotated[Session, Depends(get_db)],
                  x_portal_token: Annotated[str | None, Header()] = None) -> PortalContext:
    """Portal token in the X-Portal-Token header (never in URLs). Scoped to one invoice."""
    if not x_portal_token or len(x_portal_token) > 200:
        raise HTTPException(status_code=401, detail="Invalid portal token")
    token = db.scalar(select(PortalToken)
                      .where(PortalToken.token_hash == hash_portal_token(x_portal_token)))
    now = datetime.now(UTC)
    if token is None or token.revoked_at is not None or token.expires_at <= now:
        raise HTTPException(status_code=401, detail="Invalid portal token")
    if token.invoice_id is None or token.invoice_id != invoice_id:
        raise HTTPException(status_code=404, detail="Invoice not found")
    invoice = db.scalar(select(Invoice).where(Invoice.organization_id == token.organization_id,
                                              Invoice.id == invoice_id,
                                              Invoice.customer_id == token.customer_id))
    if invoice is None or invoice.status == "draft":
        raise HTTPException(status_code=404, detail="Invoice not found")
    return PortalContext(organization_id=token.organization_id, customer_id=token.customer_id,
                         invoice_id=invoice_id, token_id=token.id)
