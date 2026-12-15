"""Test doubles and builders for Phase 3. Simulated events are signed locally and are NOT
deliveries from Razorpay."""

import itertools
import json
import time
from dataclasses import dataclass
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.core.security import create_token
from app.integrations.razorpay.client import RazorpayRequestError
from app.integrations.razorpay.signature import compute_signature
from app.models import (
    Customer,
    Invoice,
    Membership,
    Organization,
    OutboxEvent,
    User,
)
from tests.conftest import PHASE3_DB_READY, TEST_WEBHOOK_SECRET

requires_db = pytest.mark.skipif(not PHASE3_DB_READY, reason="PostgreSQL test database unavailable")
_seq = itertools.count(1)


def uid(prefix: str) -> str:
    return f"{prefix}_{uuid4().hex[:14]}"


class FakeRazorpay:
    """In-memory stand-in for the Razorpay REST API (used as client and factory)."""

    def __init__(self):
        self.links: dict[str, dict] = {}
        self.payments: dict[str, dict] = {}
        self.calls: list[tuple[str, str]] = []
        self.fail_next_create_after_success = False

    def __call__(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return None

    def create_payment_link(self, payload: dict) -> dict:
        self.calls.append(("create", payload["reference_id"]))
        if any(l["reference_id"] == payload["reference_id"] for l in self.links.values()):
            raise RazorpayRequestError(400, "reference_id already exists")
        link_id = uid("plink")
        link = {"id": link_id, "short_url": f"https://rzp.io/i/{link_id[-8:]}",
                "status": "created", "amount": payload["amount"], "amount_paid": 0,
                "accept_partial": payload["accept_partial"], "currency": "INR",
                "reference_id": payload["reference_id"], "expire_by": payload.get("expire_by"),
                "notes": payload.get("notes", {}), "order_id": "", "payments": None}
        self.links[link_id] = link
        return dict(link)

    def find_payment_link_by_reference(self, reference_id: str) -> dict | None:
        self.calls.append(("find", reference_id))
        return next((dict(l) for l in self.links.values() if l["reference_id"] == reference_id),
                    None)

    def fetch_payment_link(self, link_id: str) -> dict:
        self.calls.append(("fetch_link", link_id))
        return json.loads(json.dumps(self.links[link_id]))

    def cancel_payment_link(self, link_id: str) -> dict:
        self.calls.append(("cancel", link_id))
        link = self.links[link_id]
        if link["status"] not in ("created", "partially_paid"):
            raise RazorpayRequestError(400, f"Payment link cannot be cancelled: {link['status']}")
        link["status"] = "cancelled"
        return dict(link)

    def fetch_payment(self, payment_id: str) -> dict:
        self.calls.append(("fetch_payment", payment_id))
        return dict(self.payments[payment_id])

    def pay(self, link_id: str, amount: int, method: str = "upi") -> dict:
        """Simulate a customer payment on the hosted page."""
        link = self.links[link_id]
        order_id = link["order_id"] or uid("order")
        link["order_id"] = order_id
        payment = {"id": uid("pay"), "entity": "payment", "amount": amount, "currency": "INR",
                   "status": "captured", "captured": True, "method": method,
                   "order_id": order_id, "created_at": int(time.time()), "notes": link["notes"]}
        self.payments[payment["id"]] = payment
        link["amount_paid"] += amount
        link["status"] = "paid" if link["amount_paid"] >= link["amount"] else "partially_paid"
        link.setdefault("payments", None)
        link["payments"] = (link["payments"] or []) + [
            {"payment_id": payment["id"], "amount": amount, "status": "captured",
             "method": method, "plink_id": link_id}]
        return dict(payment)


def link_event(event_type: str, link: dict, payment: dict | None = None) -> dict:
    payload = {"payment_link": {"entity": dict(link)}}
    if payment:
        payload["payment"] = {"entity": dict(payment)}
        payload["order"] = {"entity": {"id": payment["order_id"]}}
    return {"entity": "event", "account_id": "acc_test", "event": event_type,
            "contains": list(payload), "payload": payload, "created_at": int(time.time())}


def captured_event(payment: dict) -> dict:
    return {"entity": "event", "event": "payment.captured", "contains": ["payment"],
            "payload": {"payment": {"entity": dict(payment)}}, "created_at": int(time.time())}


def refund_event(payment: dict, amount: int, refund_id: str | None = None) -> dict:
    refund = {"id": refund_id or uid("rfnd"), "entity": "refund", "amount": amount,
              "payment_id": payment["id"], "currency": "INR", "status": "processed"}
    return {"entity": "event", "event": "refund.processed", "contains": ["refund", "payment"],
            "payload": {"refund": {"entity": refund}, "payment": {"entity": dict(payment)}},
            "created_at": int(time.time())}


def signed(body: dict, secret: str = TEST_WEBHOOK_SECRET) -> tuple[bytes, dict]:
    raw = json.dumps(body, separators=(",", ":")).encode()
    return raw, {"X-Razorpay-Signature": compute_signature(raw, secret),
                 "X-Razorpay-Event-Id": uid("evt"), "Content-Type": "application/json"}


@dataclass
class Tenant:
    org_id: UUID
    user_id: UUID
    customer_id: UUID
    invoice_id: UUID
    headers: dict


def make_tenant(session, total_paise: int = 100_000, role: str = "accountant",
                status: str = "issued") -> Tenant:
    n = next(_seq)
    org = Organization(name=f"Org {n}", slug=f"org-{uuid4().hex}")
    user = User(email=f"u{uuid4().hex}@example.test", password_hash="x", full_name="Tester")
    session.add_all([org, user])
    session.flush()
    customer = Customer(organization_id=org.id, name="Buyer Pvt Ltd", email="buyer@example.test")
    session.add_all([customer, Membership(organization_id=org.id, user_id=user.id, role=role)])
    session.flush()
    invoice = Invoice(organization_id=org.id, customer_id=customer.id,
                      number=f"INV-{uuid4().hex[:8]}", status=status, total_paise=total_paise)
    session.add(invoice)
    session.commit()
    token = create_token(str(user.id), "access")
    return Tenant(org.id, user.id, customer.id, invoice.id, {"Authorization": f"Bearer {token}"})


def outbox_for(session, webhook_event_id: UUID) -> OutboxEvent:
    return session.scalar(select(OutboxEvent).where(OutboxEvent.aggregate_id == webhook_event_id)
                          .order_by(OutboxEvent.created_at.desc()))


@pytest.fixture(autouse=False)
def jwt_secret(monkeypatch):
    """Provide a signing secret on the cached settings only, never in the process env."""
    from pydantic import SecretStr

    from app.core.config import get_settings
    settings = get_settings()
    if not settings.jwt_signing_secret or len(settings.jwt_signing_secret.get_secret_value()) < 32:
        monkeypatch.setattr(settings, "jwt_signing_secret",
                            SecretStr("test-only-jwt-secret-0123456789abcdef"))
