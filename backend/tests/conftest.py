"""Shared fixtures. Phase 3 tests use an isolated, auto-migrated PostgreSQL database."""

import os

from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url

from app.core.config import get_settings

PHASE3_TEST_DB = "cashbridge_phase3_test"
PHASE1_TEST_DB = "cashbridge_phase1_test_20261215"  # used by test_business.py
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
            for name in (PHASE1_TEST_DB, PHASE3_TEST_DB):
                if not connection.scalar(text("SELECT 1 FROM pg_database WHERE datname = :n"),
                                         {"n": name}):
                    connection.execute(text(f'CREATE DATABASE "{name}"'))
        admin.dispose()
        alembic_ini = os.path.join(os.path.dirname(__file__), "..", "alembic.ini")
        for name in (PHASE1_TEST_DB, PHASE3_TEST_DB):  # isolated databases only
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
