from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "CashBridge API"
    environment: str = "development"
    frontend_url: str = "http://localhost:3000"
    backend_url: str = "http://localhost:8000"
    cors_allowed_origins: list[str] | None = None
    database_url: SecretStr | None = None
    redis_url: SecretStr = SecretStr("redis://localhost:6379/0")
    celery_broker_url: SecretStr | None = None
    jwt_signing_secret: SecretStr | None = None
    jwt_issuer: str = "cashbridge"
    jwt_audience: str = "cashbridge-api"
    jwt_access_expiry_minutes: int = 15
    jwt_refresh_expiry_days: int = 7
    log_level: str = "INFO"
    otel_enabled: bool = False
    otel_exporter_otlp_endpoint: str | None = None
    razorpay_key_id: SecretStr | None = None
    razorpay_key_secret: SecretStr | None = None
    razorpay_test_key_id: SecretStr | None = None
    razorpay_test_key_secret: SecretStr | None = None
    razorpay_webhook_secret: SecretStr | None = None


@lru_cache
def get_settings() -> Settings:
    return Settings()
