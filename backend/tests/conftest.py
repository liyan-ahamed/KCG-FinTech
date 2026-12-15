"""Shared fixtures.

Two isolated, auto-migrated PostgreSQL databases are used:
- TEST_DATABASE (CASHBRIDGE_TEST_DATABASE): transactional tests that roll back via savepoints.
- PHASE3_TEST_DB: payment and webhook tests that commit across several sessions.
DATABASE_URL is pointed at PHASE3_TEST_DB so app sessions never reach a real database.
"""

import os

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.core.config import get_settings

TEST_DATABASE = os.environ.get("CASHBRIDGE_TEST_DATABASE", "cashbridge_phase1_test_20261215")
PHASE3_TEST_DB = "cashbridge_phase3_test"
PHASE1_TEST_DB = TEST_DATABASE  # kept for older imports
TEST_WEBHOOK_SECRET = "test-only-webhook-secret"  # signs local fixtures; not a real secret

os.environ["RAZORPAY_WEBHOOK_SECRET"] = TEST_WEBHOOK_SECRET
for name in ("RAZORPAY_KEY_ID", "RAZORPAY_KEY_SECRET", "RAZORPAY_TEST_KEY_ID",
             "RAZORPAY_TEST_KEY_SECRET"):
    os.environ[name] = ""  # tests never call the real Razorpay API
get_settings.cache_clear()

PHASE3_DB_READY = False
_base = get_settings().database_url
if _base and _base.get_secret_value():
    base_url = make_url(_base.get_secret_value())
    try:
        from alembic.config import Config

        from alembic import command
        admin = create_engine(base_url.set(database="postgres"), isolation_level="AUTOCOMMIT")
        with admin.connect() as connection:
            for name in (TEST_DATABASE, PHASE3_TEST_DB):
                if not connection.scalar(text("SELECT 1 FROM pg_database WHERE datname = :n"),
                                         {"n": name}):
                    connection.execute(text(f'CREATE DATABASE "{name}"'))
        admin.dispose()
        alembic_ini = os.path.join(os.path.dirname(__file__), "..", "alembic.ini")
        for name in (TEST_DATABASE, PHASE3_TEST_DB):  # isolated databases only
            os.environ["DATABASE_URL"] = base_url.set(database=name).render_as_string(
                hide_password=False)
            get_settings.cache_clear()
            from app.db.session import get_engine
            get_engine.cache_clear()
            command.upgrade(Config(alembic_ini), "head")
        PHASE3_DB_READY = True
    except Exception:  # noqa: BLE001 - database unavailable: DB tests skip
        PHASE3_DB_READY = False
    from app.db.session import get_engine, get_session_factory
    get_engine.cache_clear()
    get_session_factory.cache_clear()


@pytest.fixture
def db():
    """Session on TEST_DATABASE; everything is rolled back after each test.

    Route-level commits become savepoint releases, so tests never persist data.
    """
    settings = get_settings()
    if not settings.database_url:
        pytest.skip("Database URL unavailable")
    url = make_url(settings.database_url.get_secret_value()).set(database=TEST_DATABASE)
    engine = create_engine(url)
    with engine.connect() as connection:
        transaction = connection.begin()
        with Session(bind=connection, join_transaction_mode="create_savepoint",
                     expire_on_commit=False) as session:
            yield session
        if transaction.is_active:
            transaction.rollback()
    engine.dispose()


@pytest.fixture
def client(db, monkeypatch):
    from fastapi.testclient import TestClient

    from app.db.session import get_db
    from app.main import app

    monkeypatch.setenv("JWT_SIGNING_SECRET", "test-only-signing-secret-" + "x" * 16)
    get_settings.cache_clear()

    def override():
        try:
            yield db
        finally:
            db.rollback()

    app.dependency_overrides[get_db] = override
    try:
        yield TestClient(app)
    finally:
        app.dependency_overrides.clear()
        get_settings.cache_clear()
