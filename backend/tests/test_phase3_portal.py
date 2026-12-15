"""Customer portal payment APIs: invoice-scoped tokens and verified-only payment data."""

from datetime import UTC, datetime, timedelta

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import select

from app.db.session import get_session_factory
from app.main import app
from app.models import PortalToken
from app.services.outbox import process_event
from app.services.payment_processing import build_handlers
from app.services.webhooks import ingest_event
from tests.phase3_support import (  # noqa: F401 - jwt_secret is a fixture
    FakeRazorpay,
    jwt_secret,
    link_event,
    make_tenant,
    outbox_for,
    requires_db,
    uid,
)

pytestmark = [requires_db, pytest.mark.usefixtures("jwt_secret")]


@pytest.fixture
def fake():
    return FakeRazorpay()


@pytest.fixture
def client(fake, monkeypatch):
    monkeypatch.setattr("app.api.v1.payments.get_razorpay_client", fake)
    monkeypatch.setattr("app.api.v1.portal.get_razorpay_client", fake)
    return TestClient(app)


@pytest.fixture
def db():
    with get_session_factory()() as session:
        yield session


def issue(client, tenant, invoice_id=None, days=7):
    response = client.post(
        f"/api/v1/organizations/{tenant.org_id}/customers/{tenant.customer_id}/portal-tokens",
        headers=tenant.headers,
        json={"invoice_id": str(invoice_id or tenant.invoice_id),
              "expires_at": (datetime.now(UTC) + timedelta(days=days)).isoformat()})
    return response


def portal(token):
    return {"X-Portal-Token": token}


def pay_through_webhook(fake, link_provider_id, amount):
    factory = get_session_factory()
    payment = fake.pay(link_provider_id, amount)
    event = "payment_link.paid" if fake.links[link_provider_id]["status"] == "paid" \
        else "payment_link.partially_paid"
    with factory() as session:
        result = ingest_event(session, provider="razorpay", provider_event_id=uid("evt"),
                              body=link_event(event, fake.links[link_provider_id], payment))
        session.commit()
        outbox_id = outbox_for(session, result.webhook_event_id).id
    assert process_event(factory, outbox_id, build_handlers(fake)) == "processed"
    return payment


def test_portal_payment_flow(client, db, fake):
    tenant = make_tenant(db, 75_000)
    issued = issue(client, tenant)
    assert issued.status_code == 201
    token = issued.json()["token"]
    stored = db.scalar(select(PortalToken).where(PortalToken.id == issued.json()["id"]))
    assert stored.token_hash != token  # only the hash is stored
    base = f"/api/v1/portal/invoices/{tenant.invoice_id}"

    options = client.get(f"{base}/payment-options", headers=portal(token)).json()
    assert options["payable"] and options["full_payment_paise"] == 75_000
    assert options["partial_payments_allowed"] and options["active_link"] is None

    link = client.post(f"{base}/payment-link", headers=portal(token), json={}).json()
    again = client.post(f"{base}/payment-link", headers=portal(token), json={}).json()
    assert link["url"] == again["url"] and link["amount_paise"] == 75_000
    assert client.post(f"{base}/payment-link", headers=portal(token),
                       json={"amount_paise": 100}).status_code == 422

    # A browser redirect claiming success changes nothing.
    status = client.get(f"{base}/payment-status", headers=portal(token),
                        params={"razorpay_payment_link_status": "paid"}).json()
    assert status["payment_status"] == "unpaid" and status["outstanding_paise"] == 75_000
    assert client.get(f"{base}/payments", headers=portal(token)).json() == []

    provider_link = next(iter(fake.links))
    payment = pay_through_webhook(fake, provider_link, 25_000)
    balance = client.get(f"{base}/balance", headers=portal(token)).json()
    assert balance["outstanding_paise"] == 50_000 and balance["payment_status"] == "partially_paid"
    history = client.get(f"{base}/payments", headers=portal(token)).json()
    assert len(history) == 1 and history[0]["transaction_reference"] == payment["id"]
    assert history[0]["allocated_to_invoice_paise"] == 25_000
    receipts = client.get(f"{base}/receipts", headers=portal(token)).json()
    assert len(receipts) == 1 and receipts[0]["id"] == history[0]["receipt_id"]
    one = client.get(f"{base}/receipts/{receipts[0]['id']}", headers=portal(token))
    assert one.status_code == 200 and one.json()["snapshot"]["amount_paise"] == 25_000

    pay_through_webhook(fake, provider_link, 50_000)
    final = client.get(f"{base}/payment-options", headers=portal(token)).json()
    assert final["payable"] is False and final["reason"] == "Invoice is fully paid"


def test_portal_token_scope_and_validity(client, db, fake):
    tenant = make_tenant(db, 10_000)
    sibling = make_tenant(db, 10_000)
    token = issue(client, tenant).json()["token"]
    base = "/api/v1/portal/invoices/{}/balance"
    assert client.get(base.format(tenant.invoice_id), headers=portal(token)).status_code == 200
    # Another invoice, even of another tenant, is invisible to this token.
    assert client.get(base.format(sibling.invoice_id), headers=portal(token)).status_code == 404
    assert client.get(base.format(tenant.invoice_id)).status_code == 401
    assert client.get(base.format(tenant.invoice_id),
                      headers=portal("forged-token")).status_code == 401
    stored = db.scalar(select(PortalToken).where(PortalToken.invoice_id == tenant.invoice_id))
    stored.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    db.commit()
    assert client.get(base.format(tenant.invoice_id), headers=portal(token)).status_code == 401
    stored.expires_at = datetime.now(UTC) + timedelta(days=1)
    stored.revoked_at = datetime.now(UTC)
    db.commit()
    assert client.get(base.format(tenant.invoice_id), headers=portal(token)).status_code == 401


def test_portal_token_issuance_rules(client, db):
    tenant = make_tenant(db, 10_000)
    other = make_tenant(db, 10_000)
    assert issue(client, tenant, invoice_id=other.invoice_id).status_code == 404
    assert issue(client, tenant, days=365).status_code == 422
    draft = make_tenant(db, 10_000, status="draft")
    assert issue(client, draft).status_code == 404
