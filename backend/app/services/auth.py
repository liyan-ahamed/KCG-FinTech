"""Registration, login and durable refresh-token rotation.

Refresh tokens are signed JWTs; only their keyed hash is stored. Each login starts a token
family. Refreshing locks the presented row, revokes it, links its replacement and issues a new
pair. Presenting a revoked token again (reuse) revokes the whole family.
"""

from datetime import UTC, datetime, timedelta
from uuid import UUID, uuid4

import jwt
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import (
    create_token,
    decode_token,
    hash_password,
    hash_token,
    verify_password,
)
from app.models import RefreshToken, User
from app.services import audit


class AuthError(Exception):
    pass


class DuplicateEmailError(Exception):
    pass


_dummy_hash: str | None = None


def _equalize_timing(password: str) -> None:
    """Verify against a throwaway hash so unknown emails cost the same as wrong passwords."""
    global _dummy_hash
    if _dummy_hash is None:
        _dummy_hash = hash_password("cashbridge-timing-equalizer")
    verify_password(password, _dummy_hash)


def register(session: Session, email: str, full_name: str, password: str) -> User:
    if session.scalar(select(User.id).where(User.email == email)):
        raise DuplicateEmailError
    user = User(email=email, full_name=full_name.strip(), password_hash=hash_password(password))
    session.add(user)
    session.flush()
    audit.record(session, action="auth.registered", entity_type="user", entity_id=user.id,
                 actor_id=user.id, after=audit.snapshot(user, ("email", "full_name")))
    return user


def _issue_pair(session: Session, user: User, family_id: UUID) -> tuple[dict, RefreshToken]:
    settings = get_settings()
    access = create_token(str(user.id), "access")
    refresh = create_token(str(user.id), "refresh")
    row = RefreshToken(id=uuid4(), user_id=user.id, token_hash=hash_token(refresh),
                       family_id=family_id,
                       expires_at=datetime.now(UTC) + timedelta(days=settings.jwt_refresh_expiry_days))
    session.add(row)
    session.flush()
    pair = {"access_token": access, "refresh_token": refresh, "token_type": "bearer",
            "expires_in": settings.jwt_access_expiry_minutes * 60}
    return pair, row


def login(session: Session, email: str, password: str) -> dict:
    user = session.scalar(select(User).where(User.email == email.strip().lower()))
    if user is None:
        _equalize_timing(password)
        raise AuthError
    if not verify_password(password, user.password_hash) or not user.is_active:
        audit.record(session, action="auth.login_failed", entity_type="user", entity_id=user.id,
                     actor_id=user.id)
        session.commit()
        raise AuthError
    pair, row = _issue_pair(session, user, family_id=uuid4())
    audit.record(session, action="auth.login", entity_type="user", entity_id=user.id,
                 actor_id=user.id, after={"token_family_id": str(row.family_id)})
    return pair


def _revoke_family(session: Session, family_id: UUID) -> None:
    session.execute(update(RefreshToken)
                    .where(RefreshToken.family_id == family_id, RefreshToken.revoked_at.is_(None))
                    .values(revoked_at=datetime.now(UTC)))


def _locked_row(session: Session, raw_token: str) -> tuple[dict, RefreshToken]:
    try:
        claims = decode_token(raw_token, "refresh")
    except (jwt.InvalidTokenError, ValueError):
        raise AuthError
    row = session.scalar(select(RefreshToken).where(RefreshToken.token_hash == hash_token(raw_token))
                         .with_for_update())
    if row is None or str(row.user_id) != claims["sub"]:
        raise AuthError
    return claims, row


def refresh(session: Session, raw_token: str) -> dict:
    _, row = _locked_row(session, raw_token)
    now = datetime.now(UTC)
    if row.revoked_at is not None:
        # Reuse of a rotated or revoked token: treat the whole family as compromised.
        if row.family_id:
            _revoke_family(session, row.family_id)
        audit.record(session, action="auth.refresh_reuse_detected", entity_type="user",
                     entity_id=row.user_id, actor_id=row.user_id,
                     after={"token_family_id": str(row.family_id)})
        session.commit()
        raise AuthError
    if row.expires_at <= now:
        raise AuthError
    user = session.get(User, row.user_id)
    if user is None or not user.is_active:
        raise AuthError
    pair, new_row = _issue_pair(session, user, family_id=row.family_id or uuid4())
    row.revoked_at = now
    row.replaced_by_id = new_row.id
    session.flush()
    return pair


def logout(session: Session, raw_token: str, user: User) -> None:
    """Revoke the presented refresh token's family. Idempotent; foreign tokens are ignored."""
    try:
        _, row = _locked_row(session, raw_token)
    except AuthError:
        return
    if row.user_id != user.id:
        return
    if row.family_id:
        _revoke_family(session, row.family_id)
    elif row.revoked_at is None:
        row.revoked_at = datetime.now(UTC)
    audit.record(session, action="auth.logout", entity_type="user", entity_id=user.id,
                 actor_id=user.id, after={"token_family_id": str(row.family_id)})
