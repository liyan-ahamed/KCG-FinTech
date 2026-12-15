from dataclasses import dataclass
from typing import Annotated
from uuid import UUID

import jwt
from fastapi import Depends, HTTPException, Path, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import decode_token
from app.db.session import get_db
from app.models import Membership, User

bearer = HTTPBearer(auto_error=False)
DB = Annotated[Session, Depends(get_db)]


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
