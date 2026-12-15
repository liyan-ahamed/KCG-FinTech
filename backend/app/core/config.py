from functools import lru_cache

from pydantic import Field, SecretStr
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
    razorpay_api_base_url: str = "https://api.razorpay.com/v1"
    razorpay_timeout_seconds: float = 10.0
    # Verify each payment against the Razorpay API before booking it, when credentials exist.
    razorpay_verify_payments: bool = True
    payment_link_expiry_hours: int = 72
    payment_link_callback_url: str | None = None
    portal_token_max_days: int = 30
    outbox_max_attempts: int = 8
    outbox_backoff_base_seconds: float = 5.0
    outbox_backoff_cap_seconds: float = 3600.0
    outbox_stale_publish_seconds: int = 300
    outbox_dispatch_interval_seconds: float = 5.0

    def razorpay_credentials(self) -> tuple[str, str] | None:
        """Return Test Mode credentials, preferring RAZORPAY_KEY_* over RAZORPAY_TEST_KEY_*."""
        key_id = self.razorpay_key_id or self.razorpay_test_key_id
        secret = self.razorpay_key_secret or self.razorpay_test_key_secret
        if not key_id or not secret or not key_id.get_secret_value() or not secret.get_secret_value():
            return None
        return key_id.get_secret_value(), secret.get_secret_value()
    # Phase 4: payment resolution, negotiation and reminders
    business_timezone: str = "Asia/Kolkata"
    # Legacy only: read by scripts/import_legacy_documents.py. New uploads live in PostgreSQL.
    document_storage_dir: str = "var/documents"
    # Per-file upload limit; values above 5 MB are capped at 5 MB.
    max_upload_bytes: int = Field(default=5 * 1024 * 1024, gt=0)
    reminder_upcoming_days: int = 3
    reminder_overdue_stages: list[int] = [1, 7, 14, 30]
    offer_expiry_warning_hours: int = 48
    # Optional email delivery through any SMTP server; disabled by default.
    email_enabled: bool = False
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_username: str | None = None
    smtp_password: SecretStr | None = None
    smtp_use_tls: bool = True
    email_from: str | None = None
    # Phase 5: reconciliation, external payments and document intelligence.
    # Durable document storage shared by every API replica: "database" (PostgreSQL blobs,
    # default) or "filesystem" (single-node development only, DOCUMENT_STORAGE_DIR).
    document_storage_backend: str = "database"
    max_statement_upload_bytes: int = 5 * 1024 * 1024
    max_statement_rows: int = 20_000
    # Teammate-supplied integrations, loaded as "package.module:factory". Empty = unavailable,
    # and the deterministic baseline is used and reported as a fallback.
    reconciliation_model_entrypoint: str | None = None
    reconciliation_model_path: str | None = None
    duplicate_detector_entrypoint: str | None = None
    document_extractor_entrypoint: str | None = None
    reconciliation_date_window_days: int = 45
    reconciliation_max_candidates: int = 5
    # Model scores are only presented as probabilities when calibration has been verified.
    reconciliation_model_calibrated: bool = False
    three_way_price_tolerance_bps: int = 0


@lru_cache
def get_settings() -> Settings:
    return Settings()
