"""Portal tokens: 256-bit random secrets; only a keyed HMAC-SHA256 of each is stored."""

from app.core.security import generate_opaque_token, hash_token


def generate_portal_token() -> str:
    return generate_opaque_token()


def hash_portal_token(token: str) -> str:
    return hash_token(token)
