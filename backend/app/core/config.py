from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", env_file_encoding="utf-8", extra="ignore")

    app_name: str = "CashBridge API"
    environment: str = "development"
    frontend_url: str = "http://localhost:3000"
    database_url: SecretStr | None = None
    razorpay_test_key_id: SecretStr | None = None
    razorpay_test_key_secret: SecretStr | None = None
    razorpay_webhook_secret: SecretStr | None = None


@lru_cache
def get_settings() -> Settings:
    return Settings()
