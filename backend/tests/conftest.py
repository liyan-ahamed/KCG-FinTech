"""Shared fixtures for database-backed API tests.

Tests run against the isolated database used by Phase 1 tests (created and migrated on first
use, never dropped). Each test runs inside one outer transaction that is rolled back; route
commits become savepoint releases, so nothing persists.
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

TEST_DB = "cashbridge_phase1_test_20261215"
SECRET = "phase4-test-signing-secret-" + "x" * 16


def _ensure_test_database(base_url) -> None:
    admin = create_engine(base_url.set(database="postgres"), isolation_level="AUTOCOMMIT")
    with admin.connect() as connection:
        if not connection.scalar(text("SELECT 1 FROM pg_database WHERE datname = :n"),
                                 {"n": TEST_DB}):
            connection.execute(text(f'CREATE DATABASE "{TEST_DB}"'))
    admin.dispose()


@pytest.fixture(scope="session")
def test_engine():
    settings = get_settings()
    if not settings.database_url:
        pytest.skip("Database URL unavailable")
    base = make_url(settings.database_url.get_secret_value())
    _ensure_test_database(base)
    url = base.set(database=TEST_DB)
    previous = os.environ.get("DATABASE_URL")
    os.environ["DATABASE_URL"] = url.render_as_string(hide_password=False)
    get_settings.cache_clear()
    from app.db.session import get_engine
    get_engine.cache_clear()
    from alembic.config import Config

    from alembic import command
    command.upgrade(Config(os.path.join(os.path.dirname(__file__), "..", "alembic.ini")), "head")
    engine = create_engine(url)
    yield engine
    engine.dispose()
    if previous is None:
        os.environ.pop("DATABASE_URL", None)
    else:
        os.environ["DATABASE_URL"] = previous
    get_settings.cache_clear()
    get_engine.cache_clear()


@pytest.fixture
def session(test_engine):
    with test_engine.connect() as connection:
        transaction = connection.begin()
        with Session(connection, join_transaction_mode="create_savepoint",
                     expire_on_commit=False) as db:
            yield db
        transaction.rollback()


@pytest.fixture
def settings_env(monkeypatch, tmp_path):
    monkeypatch.setenv("JWT_SIGNING_SECRET", SECRET)
    monkeypatch.setenv("DOCUMENT_STORAGE_DIR", str(tmp_path / "documents"))
    monkeypatch.setenv("MAX_UPLOAD_BYTES", "2048")
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


class FakeRazorpay:
    def __init__(self):
        self.created: list[dict] = []
        self.cancelled: list[str] = []

    def create_payment_link(self, **kwargs):
        from app.integrations.razorpay.client import ProviderLink
        self.created.append(kwargs)
        link_id = f"plink_{uuid4().hex[:14]}"
        return ProviderLink(id=link_id, url=f"https://rzp.io/i/{link_id}", status="created")

    def cancel_payment_link(self, provider_link_id):
        self.cancelled.append(provider_link_id)
        return "cancelled"


@pytest.fixture
def razorpay(monkeypatch):
    fake = FakeRazorpay()
    monkeypatch.setattr("app.integrations.razorpay.client.get_client", lambda: fake)
    return fake


@pytest.fixture
def client(session, settings_env):
    from fastapi.testclient import TestClient

    from app.api.dependencies import get_db
    from app.main import app

    def override():
        yield session
    app.dependency_overrides[get_db] = override
    with TestClient(app) as test_client:
        yield test_client
    app.dependency_overrides.clear()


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
                      status="issued", total_paise=100_000, due_date=due)
    second = Invoice(organization_id=org.id, customer_id=customer.id, number="INV-101",
                     status="issued", total_paise=50_000, due_date=due)
    session.add_all([invoice, second])
    session.flush()
    return World(org.id, other.id, users, customer.id, other_customer.id, invoice.id, second.id,
                 foreign.id)


def portal_headers(session, world: World, customer_id=None, invoice_id=None,
                   expires_in=timedelta(days=1)) -> dict:
    from app.services.common import Actor, now
    from app.services.portal import issue_portal_token
    _, raw = issue_portal_token(session, world.org_id, customer_id or world.customer_id,
                                now() + expires_in, invoice_id, Actor.system())
    session.flush()
    return {"Authorization": f"Bearer {raw}"}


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
    session.flush()
    return allocation
