from unittest.mock import patch

import jwt
import pytest
from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from pydantic import SecretStr

from app.api.dependencies import require_roles
from app.core.config import Settings
from app.core.security import create_token, decode_token, hash_password, verify_password


@pytest.fixture
def signing_settings():
    return Settings(_env_file=None, jwt_signing_secret=SecretStr("x" * 32))


def test_password_hashing():
    encoded = hash_password("correct horse battery staple")
    assert encoded.startswith("$argon2id$")
    assert verify_password("correct horse battery staple", encoded)
    assert not verify_password("wrong", encoded)


def test_token_type_and_signature(signing_settings):
    with patch("app.core.security.get_settings", return_value=signing_settings):
        access = create_token("user-1", "access", ["reader"])
        assert decode_token(access)["roles"] == ["reader"]
        with pytest.raises(jwt.InvalidTokenError):
            decode_token(access, "refresh")
        with pytest.raises(jwt.InvalidTokenError):
            decode_token(access + "x")


def test_expired_token(signing_settings):
    with patch("app.core.security.get_settings", return_value=signing_settings):
        token = jwt.encode({"sub": "user", "type": "access", "iat": 1, "nbf": 1,
                            "exp": 2, "jti": "id", "iss": "cashbridge",
                            "aud": "cashbridge-api"}, "x" * 32, algorithm="HS256")
        with pytest.raises(jwt.ExpiredSignatureError):
            decode_token(token)


def test_missing_signing_key_rejected():
    with patch("app.core.security.get_settings", return_value=Settings(_env_file=None)), pytest.raises(ValueError):
        create_token("user", "access")


def test_role_dependency(signing_settings):
    app = FastAPI()

    @app.get("/protected", dependencies=[Depends(require_roles("reviewer"))])
    def protected():
        return {"status": "ok"}

    with patch("app.core.security.get_settings", return_value=signing_settings):
        client = TestClient(app)
        assert client.get("/protected").status_code == 401
        without_role = create_token("user", "access")
        assert client.get("/protected", headers={"Authorization": f"Bearer {without_role}"}).status_code == 403
        with_role = create_token("user", "access", ["reviewer"])
        assert client.get("/protected", headers={"Authorization": f"Bearer {with_role}"}).status_code == 200
