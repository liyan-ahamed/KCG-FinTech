from uuid import uuid4

import pytest
from pydantic import ValidationError
from sqlalchemy import create_engine
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.integrations.matching import MatchResult
from app.models import Customer, Invoice, Organization, Payment, PaymentAllocation, WebhookEvent
from app.schemas.business import InvoiceCreate, PaymentCreate, UserResponse
from app.services.allocations import AllocationError, allocate_payment, outstanding_paise
from app.services.transitions import require_transition


@pytest.fixture
def db():
    settings = get_settings()
    if not settings.database_url:
        pytest.skip("Database URL unavailable")
    from sqlalchemy.engine import make_url
    url = make_url(settings.database_url.get_secret_value()).set(
        database="cashbridge_phase1_test_20261215")
    engine = create_engine(url)
    with engine.connect() as connection:
        transaction = connection.begin()
        with Session(connection) as session:
            yield session
        if transaction.is_active:
            transaction.rollback()
    engine.dispose()


def fixture_records(db):
    org = Organization(name="Acme", slug=f"acme-{uuid4().hex}")
    other = Organization(name="Other", slug=f"other-{uuid4().hex}")
    db.add_all([org, other])
    db.flush()
    customer = Customer(organization_id=org.id, name="Buyer")
    db.add(customer)
    db.flush()
    invoice = Invoice(organization_id=org.id, customer_id=customer.id, number="INV-1",
                      status="issued", total_paise=10_000)
    payment = Payment(organization_id=org.id, customer_id=customer.id,
                      amount_paise=8_000, method="upi", status="confirmed")
    db.add_all([invoice, payment])
    db.flush()
    return org, other, customer, invoice, payment


def test_allocation_limits_and_partial_balance(db):
    org, _, _, invoice, payment = fixture_records(db)
    allocate_payment(db, org.id, payment.id, invoice.id, 5_000)
    assert outstanding_paise(db, org.id, invoice.id) == 5_000
    with pytest.raises(AllocationError, match="available payment"):
        allocate_payment(db, org.id, payment.id, invoice.id, 4_000)
    allocate_payment(db, org.id, payment.id, invoice.id, 3_000)
    assert outstanding_paise(db, org.id, invoice.id) == 2_000


def test_tenant_scope_and_cross_tenant_fk(db):
    org, other, _, invoice, payment = fixture_records(db)
    with pytest.raises(AllocationError, match="not found"):
        allocate_payment(db, other.id, payment.id, invoice.id, 1)
    foreign_payment = Payment(organization_id=other.id, amount_paise=100,
                              method="bank", status="confirmed")
    db.add(foreign_payment)
    db.flush()
    with pytest.raises(AllocationError, match="not found"):
        allocate_payment(db, org.id, foreign_payment.id, invoice.id, 1)


def test_unique_invoice_number(db):
    org, _, customer, _, _ = fixture_records(db)
    db.add(Invoice(organization_id=org.id, customer_id=customer.id,
                   number="INV-1", total_paise=100))
    with pytest.raises(IntegrityError):
        db.flush()


def test_database_rejects_cross_organization_allocation(db):
    _, other, _, invoice, payment = fixture_records(db)
    db.add(PaymentAllocation(organization_id=other.id, payment_id=payment.id,
                             invoice_id=invoice.id, amount_paise=100))
    with pytest.raises(IntegrityError):
        db.flush()


def test_unique_webhook_event_identity(db):
    db.add_all([WebhookEvent(provider="razorpay", provider_event_id="evt-one", payload={}),
                WebhookEvent(provider="razorpay", provider_event_id="evt-one", payload={})])
    with pytest.raises(IntegrityError):
        db.flush()


def test_schema_and_states():
    with pytest.raises(ValidationError):
        PaymentCreate(amount_paise=0, method="cash")
    with pytest.raises(ValidationError):
        InvoiceCreate(customer_id=uuid4(), number="X", items=[])
    assert "password_hash" not in UserResponse.model_fields
    with pytest.raises(ValidationError):
        MatchResult(candidates=[], model_version="v1", requires_manual_review=False)
    require_transition("invoice", "draft", "issued")
    with pytest.raises(ValueError):
        require_transition("invoice", "void", "issued")
