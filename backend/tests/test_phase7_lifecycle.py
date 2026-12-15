"""Phase 7 end-to-end lifecycle through the public HTTP API.

Covers demo scenario steps 1-6: a Rs 1,00,000 invoice, the customer portal, a Rs 30,000
partial payment delivered as a signed webhook and processed through the PostgreSQL outbox,
duplicate delivery, an instalment request and business approval. Razorpay is the in-memory
fake and events are signed locally with the test secret: these are NOT Razorpay deliveries.
"""

from datetime import timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.db.session import get_session_factory
from app.main import app
from app.models import AuditLog, Payment, PaymentAllocation, WebhookEvent
from app.services import outbox as outbox_service
from app.services.common import business_today
from app.services.payment_processing import build_handlers
from tests.phase3_support import (  # noqa: F401 - jwt_secret is a fixture
    FakeRazorpay,
    jwt_secret,
    link_event,
    outbox_for,
    requires_db,
    signed,
)

pytestmark = [requires_db, pytest.mark.usefixtures("jwt_secret")]

RUPEE = 100  # paise
INVOICE_TOTAL = 100_000 * RUPEE
FIRST_PAYMENT = 30_000 * RUPEE


@pytest.fixture
def fake():
    return FakeRazorpay()


@pytest.fixture
def client(fake, monkeypatch):
    for module in ("app.api.v1.payments", "app.api.v1.portal_payments",
                   "app.api.v1.negotiation", "app.api.v1.portal_resolution",
                   "app.services.payment_processing"):
        monkeypatch.setattr(f"{module}.get_razorpay_client", fake)
    monkeypatch.setattr("app.api.v1.webhooks.kick_dispatch", lambda: None)
    return TestClient(app)


def _user(client, label: str) -> dict:
    email = f"{label}-{uuid4().hex[:10]}@cashbridge.example"
    password = "fictional-" + uuid4().hex
    assert client.post("/api/v1/auth/register", json={
        "email": email, "full_name": label.title(), "password": password}).status_code == 201
    login = client.post("/api/v1/auth/login", json={"email": email, "password": password})
    assert login.status_code == 200
    return {"Authorization": f"Bearer {login.json()['access_token']}"}


def _org(client, headers) -> str:
    response = client.post("/api/v1/organizations", headers=headers,
                           json={"name": "Lifecycle Co", "slug": f"life-{uuid4().hex[:12]}"})
    assert response.status_code == 201
    return response.json()["id"]


def _deliver(client, fake, provider_link: dict, payment: dict, event_id: str):
    event = "payment_link.paid" if provider_link["status"] == "paid" \
        else "payment_link.partially_paid"
    raw, headers = signed(link_event(event, provider_link, payment))
    headers["X-Razorpay-Event-Id"] = event_id
    return client.post("/api/v1/webhooks/razorpay", content=raw, headers=headers)


def _process_pending(factory, fake, event_id: str) -> str:
    with factory() as session:
        stored = session.scalar(select(WebhookEvent).where(
            WebhookEvent.provider_event_id == event_id))
        outbox_id = outbox_for(session, stored.id).id
    return outbox_service.process_event(factory, outbox_id, build_handlers(fake))


def test_invoice_partial_payment_and_negotiation_lifecycle(client, fake):
    factory = get_session_factory()
    owner = _user(client, "owner")
    org_id = _org(client, owner)
    base = f"/api/v1/organizations/{org_id}"

    # 1. Business creates and issues a Rs 1,00,000 customer invoice.
    customer = client.post(f"{base}/customers", headers=owner,
                           json={"name": "Fictional Buyer", "email": "ap@buyer.example"})
    assert customer.status_code == 201
    due = business_today() + timedelta(days=30)
    invoice = client.post(f"{base}/invoices", headers=owner, json={
        "customer_id": customer.json()["id"], "number": f"LC-{uuid4().hex[:6]}",
        "due_date": str(due),
        "items": [{"description": "Fictional goods", "quantity": 1,
                   "unit_price_paise": INVOICE_TOTAL}]})
    assert invoice.status_code == 201
    invoice_id = invoice.json()["id"]
    assert client.post(f"{base}/invoices/{invoice_id}/issue", headers=owner).status_code == 200

    # 2. Customer opens the secure portal with an invoice-scoped token.
    issued = client.post(f"{base}/invoices/{invoice_id}/portal-tokens", headers=owner, json={})
    assert issued.status_code == 201
    portal = {"X-Portal-Token": issued.json()["token"]}
    portal_base = f"/api/v1/portal/invoices/{invoice_id}"
    assert client.get(portal_base, headers=portal).status_code == 200
    assert client.get(portal_base, headers={"X-Portal-Token": "wrong"}).status_code == 401

    # 3. Customer pays Rs 30,000 on a partial-payment link; webhook is verified and persisted.
    link = client.post(f"{portal_base}/payment-link", headers=portal, json={})
    assert link.status_code in (200, 201), link.text
    provider_id = next(iter(fake.links))
    payment = fake.pay(provider_id, FIRST_PAYMENT)
    event_id = f"evt_{uuid4().hex[:14]}"
    first = _deliver(client, fake, fake.links[provider_id], payment, event_id)
    assert first.status_code == 204
    assert _process_pending(factory, fake, event_id) == "processed"

    # 4. Outstanding balance becomes Rs 70,000 (staff and portal views agree).
    balance = client.get(f"{base}/invoices/{invoice_id}/balance", headers=owner).json()
    assert balance["outstanding_paise"] == INVOICE_TOTAL - FIRST_PAYMENT
    assert balance["payment_status"] == "partially_paid"
    portal_balance = client.get(f"{portal_base}/balance", headers=portal).json()
    assert portal_balance["outstanding_paise"] == INVOICE_TOTAL - FIRST_PAYMENT

    # Duplicate delivery of the same event and a new event for the same payment never
    # create a second payment or allocation.
    again = _deliver(client, fake, fake.links[provider_id], payment, event_id)
    assert again.status_code == 204 and again.headers["X-CashBridge-Webhook"] == "duplicate"
    other_event = f"evt_{uuid4().hex[:14]}"
    assert _deliver(client, fake, fake.links[provider_id], payment, other_event) \
        .status_code == 204
    _process_pending(factory, fake, other_event)
    with factory() as session:
        payments = session.scalars(select(Payment).where(
            Payment.provider_payment_id == payment["id"])).all()
        assert len(payments) == 1
        allocated = session.scalar(select(func.sum(PaymentAllocation.amount_paise)).where(
            PaymentAllocation.payment_id == payments[0].id,
            PaymentAllocation.status == "active"))
        assert allocated == FIRST_PAYMENT
    assert client.get(f"{base}/invoices/{invoice_id}/balance", headers=owner) \
        .json()["outstanding_paise"] == INVOICE_TOTAL - FIRST_PAYMENT

    # 5. Customer requests a two-part instalment plan for the remaining Rs 70,000.
    remaining = INVOICE_TOTAL - FIRST_PAYMENT
    plan = [{"due_date": str(due + timedelta(days=15)), "amount_paise": remaining // 2},
            {"due_date": str(due + timedelta(days=45)), "amount_paise": remaining // 2}]
    proposal = client.post(f"{portal_base}/agreements", headers=portal,
                           json={"kind": "instalment", "instalments": plan})
    assert proposal.status_code == 201, proposal.text
    agreement_id = proposal.json()["id"]

    # 6. Business approves; the instalment schedule becomes active.
    approved = client.post(f"{base}/agreements/{agreement_id}/approve", headers=owner)
    assert approved.status_code == 200, approved.text
    assert approved.json()["status"] == "accepted"
    detail = client.get(f"{base}/agreements/{agreement_id}", headers=owner).json()
    assert [row["amount_paise"] for row in detail["instalments"]] == [remaining // 2] * 2
    # Negotiation never changes the balance by itself.
    assert client.get(f"{base}/invoices/{invoice_id}/balance", headers=owner) \
        .json()["outstanding_paise"] == remaining

    # Another organization cannot read or act on any of it.
    outsider = _user(client, "outsider")
    _org(client, outsider)
    assert client.get(f"{base}/invoices/{invoice_id}", headers=outsider).status_code in (403, 404)
    assert client.post(f"{base}/agreements/{agreement_id}/approve",
                       headers=outsider).status_code in (403, 404)

    # Financial actions are audited.
    with factory() as session:
        actions = set(session.scalars(select(AuditLog.action).where(
            AuditLog.organization_id == org_id)))
    assert actions, "expected audit entries for the organization"
