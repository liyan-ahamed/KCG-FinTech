from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy.exc import OperationalError

from app.main import app

client = TestClient(app)


def test_health():
    response = client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_database_health_success():
    with patch("app.api.health.check_database"):
        response = client.get("/health/db")
    assert response.status_code == 200
    assert response.json() == {"status": "ok"}


def test_database_health_unavailable():
    with patch("app.api.health.check_database", side_effect=OperationalError(None, None, Exception())):
        response = client.get("/health/db")
    assert response.status_code == 503
    assert response.json() == {"status": "unavailable"}


def test_database_health_unconfigured():
    with patch("app.api.health.check_database", side_effect=ValueError("missing")):
        assert client.get("/health/db").status_code == 503


def test_readiness_success():
    with patch("app.api.health.check_database"), patch("app.api.health.Redis.from_url") as redis:
        assert client.get("/health/ready").status_code == 200
        redis.return_value.ping.assert_called_once()


def test_readiness_redis_failure():
    from redis.exceptions import ConnectionError
    with patch("app.api.health.check_database"), patch("app.api.health.Redis.from_url") as redis:
        redis.return_value.ping.side_effect = ConnectionError("unavailable")
        assert client.get("/health/ready").status_code == 503


def test_correlation_id_is_propagated_only_when_safe():
    kept = client.get("/health", headers={"X-Correlation-ID": "frontend-abc.123"})
    assert kept.headers["X-Correlation-ID"] == "frontend-abc.123"
    assert kept.headers["X-Request-ID"] != "frontend-abc.123"
    replaced = client.get("/health", headers={"X-Correlation-ID": "bad value <script>"})
    assert replaced.headers["X-Correlation-ID"] != "bad value <script>"
    assert len(replaced.headers["X-Correlation-ID"]) == 36
