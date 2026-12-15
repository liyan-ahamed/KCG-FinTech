import os

import pytest
from sqlalchemy import create_engine
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.core.config import get_settings

TEST_DATABASE = os.environ.get("CASHBRIDGE_TEST_DATABASE", "cashbridge_phase1_test_20261215")


@pytest.fixture
def db():
    """Session on the isolated test database; everything is rolled back after each test.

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
