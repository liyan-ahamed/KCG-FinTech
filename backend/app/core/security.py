"""Primitives only. Refresh rotation requires the durable design in docs/security.md."""
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import jwt
from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

from app.core.config import get_settings

_hasher = PasswordHasher()


def hash_password(password: str) -> str:
    return _hasher.hash(password)


def verify_password(password: str, encoded: str) -> bool:
    try:
        return _hasher.verify(encoded, password)
    except (VerificationError, InvalidHashError):
        return False


def _key() -> str:
    secret = get_settings().jwt_signing_secret
    if secret is None or len(secret.get_secret_value()) < 32:
        raise ValueError("JWT_SIGNING_SECRET must contain at least 32 characters")
    return secret.get_secret_value()


def create_token(subject: str, token_type: str, roles: list[str] | None = None) -> str:
    if not subject or token_type not in {"access", "refresh"}:
        raise ValueError("Invalid subject or token type")
    settings = get_settings()
    duration = (timedelta(minutes=settings.jwt_access_expiry_minutes) if token_type == "access"
                else timedelta(days=settings.jwt_refresh_expiry_days))
    if duration.total_seconds() <= 0:
        raise ValueError("Token expiry must be positive")
    now = datetime.now(UTC)
    claims = {"sub": subject, "type": token_type, "iat": now, "nbf": now,
              "iss": settings.jwt_issuer, "aud": settings.jwt_audience,
              "exp": now + duration, "jti": str(uuid4()), "roles": roles or []}
    return jwt.encode(claims, _key(), algorithm="HS256")


def decode_token(token: str, expected_type: str = "access") -> dict:
    if expected_type not in {"access", "refresh"}:
        raise ValueError("Invalid token type")
    settings = get_settings()
    claims = jwt.decode(token, _key(), algorithms=["HS256"], issuer=settings.jwt_issuer,
                        audience=settings.jwt_audience,
                        options={"require": ["sub", "type", "iat", "nbf", "exp", "jti", "iss", "aud"]})
    roles = claims.get("roles", [])
    if (claims.get("type") != expected_type or not isinstance(roles, list)
            or not all(isinstance(role, str) for role in roles)):
        raise jwt.InvalidTokenError("Invalid token claims")
    return claims
