"""Shared fixtures.

Two isolated, auto-migrated PostgreSQL databases are used:
- TEST_DATABASE (CASHBRIDGE_TEST_DATABASE): transactional tests that roll back via savepoints.
- PHASE3_TEST_DB: payment and webhook tests that commit across several sessions.
DATABASE_URL is pointed at PHASE3_TEST_DB so app sessions never reach a real database.
"""

import os
from dataclasses import dataclass
from datetime import timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import Session

from app.core.config import get_settings

TEST_DATABASE = os.environ.get("CASHBRIDGE_TEST_DATABASE", "cashbridge_phase1_test_20261215")
PHASE3_TEST_DB = "cashbridge_phase3_test"
PHASE1_TEST_DB = TEST_DATABASE  # kept for older imports
TEST_WEBHOOK_SECRET = "test-only-webhook-secret"  # signs local fixtures; not a real secret
TEST_JWT_SECRET = "test-only-signing-secret-" + "x" * 16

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

    monkeypatch.setenv("JWT_SIGNING_SECRET", TEST_JWT_SECRET)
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


# Phase 4 fixtures ---------------------------------------------------------------------------

@pytest.fixture
def session(db):
    """Phase 4 name for the rolled-back TEST_DATABASE session."""
    return db


@pytest.fixture
def settings_env(monkeypatch, tmp_path):
    monkeypatch.setenv("JWT_SIGNING_SECRET", TEST_JWT_SECRET)
    monkeypatch.setenv("DOCUMENT_STORAGE_DIR", str(tmp_path / "documents"))
    monkeypatch.setenv("MAX_UPLOAD_BYTES", "2048")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def razorpay(monkeypatch):
    """Phase 3 in-memory Razorpay double, wired into every route that creates or cancels links."""
    from tests.phase3_support import FakeRazorpay
    fake = FakeRazorpay()
    for module in ("app.api.v1.payments", "app.api.v1.portal_payments",
                   "app.api.v1.negotiation", "app.api.v1.portal_resolution",
                   "app.services.payment_processing"):
        monkeypatch.setattr(f"{module}.get_razorpay_client", fake)
    return fake


@dataclass
class World:
    org_id: UUID
    other_org_id: UUID
    users: dict
    customer_id: UUID
    other_customer_id: UUID
    invoice_id: UUID
    second_invoice_id: UUID
    foreign_admin_id: UUID

    def auth(self, role: str) -> dict:
        from app.core.security import create_token
        return {"Authorization": f"Bearer {create_token(str(self.users[role]), 'access')}"}

    def foreign_auth(self) -> dict:
        from app.core.security import create_token
        return {"Authorization": f"Bearer {create_token(str(self.foreign_admin_id), 'access')}"}


@pytest.fixture
def world(session, settings_env) -> World:
    from app.models import Customer, Invoice, Membership, Organization, User
    from app.services.common import business_today
    org = Organization(name="Acme Traders", slug=f"acme-{uuid4().hex}")
    other = Organization(name="Other Co", slug=f"other-{uuid4().hex}")
    session.add_all([org, other])
    session.flush()
    users = {}
    for role in ("owner", "admin", "accountant", "staff"):
        user = User(email=f"{role}-{uuid4().hex}@example.test", password_hash="x",
                    full_name=f"{role.title()} User")
        session.add(user)
        session.flush()
        session.add(Membership(organization_id=org.id, user_id=user.id, role=role))
        users[role] = user.id
    foreign = User(email=f"foreign-{uuid4().hex}@example.test", password_hash="x",
                   full_name="Foreign Admin")
    session.add(foreign)
    session.flush()
    session.add(Membership(organization_id=other.id, user_id=foreign.id, role="admin"))
    customer = Customer(organization_id=org.id, name="Blue Lotus", email="ap@bluelotus.test")
    other_customer = Customer(organization_id=org.id, name="Green Leaf")
    session.add_all([customer, other_customer])
    session.flush()
    due = business_today() + timedelta(days=10)
    invoice = Invoice(organization_id=org.id, customer_id=customer.id, number="INV-100",
                      status="issued", total_paise=100_000, subtotal_paise=100_000,
                      due_date=due)
    second = Invoice(organization_id=org.id, customer_id=customer.id, number="INV-101",
                     status="issued", total_paise=50_000, subtotal_paise=50_000, due_date=due)
    session.add_all([invoice, second])
    # Commit (a savepoint release): the client rolls back uncommitted work after each request.
    session.commit()
    return World(org.id, other.id, users, customer.id, other_customer.id, invoice.id, second.id,
                 foreign.id)


def portal_headers(session, world: World, customer_id=None, invoice_id=None,
                   expires_in=timedelta(days=1)) -> dict:
    """Issue a portal token through the Phase 2 service; sent in the X-Portal-Token header."""
    from app.models import PortalToken
    from app.services import portal
    from app.services.common import now
    expires_at = now() + expires_in
    if expires_in < timedelta(minutes=10):
        # Short-lived tokens are below the issue-time minimum; issue, then shorten.
        token, raw, _ = portal.issue(session, world.org_id, customer_id or world.customer_id,
                                     invoice_id, None, world.users["owner"])
        session.get(PortalToken, token.id).expires_at = expires_at
    else:
        _, raw, _ = portal.issue(session, world.org_id, customer_id or world.customer_id,
                                 invoice_id, expires_at, world.users["owner"])
    session.commit()
    return {"X-Portal-Token": raw}


def pay(session, world: World, amount: int, invoice_id=None):
    """Record a confirmed payment and allocate it through the locked allocation service."""
    from app.models import Payment
    from app.services.allocations import allocate_payment
    payment = Payment(organization_id=world.org_id, customer_id=world.customer_id,
                      amount_paise=amount, method="upi", status="confirmed",
                      external_reference=f"UPI-{uuid4().hex}")
    session.add(payment)
    session.flush()
    allocation = allocate_payment(session, world.org_id, payment.id,
                                  invoice_id or world.invoice_id, amount)
    session.commit()
    return allocation
