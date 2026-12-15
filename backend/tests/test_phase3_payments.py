"""Phase 3: Razorpay payment links, webhook ingestion, outbox processing and integrity.

All Razorpay traffic here is simulated with locally signed fixtures and an in-memory fake.
"""

import threading
from datetime import UTC, datetime, timedelta
from uuid import uuid4

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select

from app.db.session import get_session_factory
from app.integrations.razorpay.signature import compute_signature, verify_webhook_signature
from app.main import app
from app.models import (
    AuditLog,
    FinancialAdjustment,
    Invoice,
    OutboxEvent,
    Payment,
    PaymentAllocation,
    PaymentReceipt,
    WebhookEvent,
)
from app.services import outbox as outbox_service
from app.services.allocations import approve_adjustment, outstanding_paise
from app.services.balances import invoice_balance, unapplied_paise
from app.services.payment_links import create_or_reuse_link, next_link_status
from app.services.payment_processing import build_handlers
from app.services.receipts import ensure_receipt
from app.services.webhooks import ingest_event
from tests.phase3_support import (  # noqa: F401 - jwt_secret is a fixture
    FakeRazorpay,
    captured_event,
    jwt_secret,
    link_event,
    make_tenant,
    outbox_for,
    refund_event,
    requires_db,
    signed,
    uid,
)

pytestmark = [requires_db, pytest.mark.usefixtures("jwt_secret")]


@pytest.fixture
def factory():
    return get_session_factory()


@pytest.fixture
def db(factory):
    with factory() as session:
        yield session


@pytest.fixture
def fake():
    return FakeRazorpay()


@pytest.fixture
def handlers(fake):
    return build_handlers(fake)


@pytest.fixture
def client(fake, monkeypatch):
    monkeypatch.setattr("app.api.v1.payments.get_razorpay_client", fake)
    monkeypatch.setattr("app.api.v1.portal_payments.get_razorpay_client", fake)
    monkeypatch.setattr("app.api.v1.webhooks.kick_dispatch", lambda: None)
    return TestClient(app)


def new_link(db, tenant, fake, accept_partial=True):
    link, _created = create_or_reuse_link(db, tenant.org_id, tenant.invoice_id,
                                         accept_partial=accept_partial, client_factory=fake)
    db.commit()
    return link


def ingest(factory, body, event_id=None):
    with factory() as session:
        result = ingest_event(session, provider="razorpay",
                              provider_event_id=event_id or uid("evt"), body=body)
        session.commit()
        return result


def deliver(factory, handlers, body, event_id=None):
    result = ingest(factory, body, event_id)
    with factory() as session:
        outbox_id = outbox_for(session, result.webhook_event_id).id
    status = outbox_service.process_event(factory, outbox_id, handlers)
    return result.webhook_event_id, status


def fake_credentials(monkeypatch):
    """Pretend Test Mode keys exist so API verification runs (against the fake client)."""
    from pydantic import SecretStr

    from app.core.config import get_settings
    monkeypatch.setattr(get_settings(), "razorpay_key_id", SecretStr("rzp_test_fakefakefake"))
    monkeypatch.setattr(get_settings(), "razorpay_key_secret", SecretStr("fake-secret"))


def payments_for(db, org_id):
    db.expire_all()
    return db.scalars(select(Payment).where(Payment.organization_id == org_id)).all()


# --- signatures and the webhook endpoint -------------------------------------------------

def test_signature_verification():
    raw = b'{"event":"payment_link.paid"}'
    good = compute_signature(raw, "secret")
    assert verify_webhook_signature(raw, good, "secret")
    assert not verify_webhook_signature(raw + b" ", good, "secret")
    assert not verify_webhook_signature(raw, good, "other")
    assert not verify_webhook_signature(raw, None, "secret")


def test_invalid_signature_rejected_and_not_stored(client, db):
    raw, headers = signed(captured_event({"id": uid("pay"), "amount": 100}))
    headers["X-Razorpay-Signature"] = "0" * 64
    response = client.post("/api/v1/webhooks/razorpay", content=raw, headers=headers)
    assert response.status_code == 401
    assert db.scalar(select(func.count()).select_from(WebhookEvent).where(
        WebhookEvent.provider_event_id == headers["X-Razorpay-Event-Id"])) == 0


def test_tampered_body_rejected(client):
    raw, headers = signed(captured_event({"id": uid("pay"), "amount": 100}))
    response = client.post("/api/v1/webhooks/razorpay", content=raw.replace(b"100", b"999"),
                           headers=headers)
    assert response.status_code == 401


def test_missing_webhook_secret_reports_configuration(client, monkeypatch):
    from app.core.config import get_settings
    monkeypatch.setattr(get_settings(), "razorpay_webhook_secret", None)
    raw, headers = signed(captured_event({"id": uid("pay"), "amount": 100}))
    response = client.post("/api/v1/webhooks/razorpay", content=raw, headers=headers)
    assert response.status_code == 503


def test_valid_webhook_persists_event_and_outbox_then_duplicate_is_acknowledged(client, db):
    raw, headers = signed(captured_event({"id": uid("pay"), "amount": 100}))
    first = client.post("/api/v1/webhooks/razorpay", content=raw, headers=headers)
    second = client.post("/api/v1/webhooks/razorpay", content=raw, headers=headers)
    assert first.status_code == second.status_code == 204
    assert first.headers["X-CashBridge-Webhook"] == "accepted"
    assert second.headers["X-CashBridge-Webhook"] == "duplicate"
    events = db.scalars(select(WebhookEvent).where(
        WebhookEvent.provider_event_id == headers["X-Razorpay-Event-Id"])).all()
    assert len(events) == 1 and events[0].event_type == "payment.captured"
    outbox = db.scalars(select(OutboxEvent).where(OutboxEvent.aggregate_id == events[0].id)).all()
    assert len(outbox) == 1 and outbox[0].status == "pending"


def test_invalid_json_with_valid_signature_rejected(client):
    raw = b"not json"
    headers = {"X-Razorpay-Signature": compute_signature(raw, "test-only-webhook-secret")}
    assert client.post("/api/v1/webhooks/razorpay", content=raw,
                       headers=headers).status_code == 400


# --- payment links -----------------------------------------------------------------------

def test_payment_link_creation_is_retry_safe(client, db, fake):
    tenant = make_tenant(db, 150_000)
    url = f"/api/v1/organizations/{tenant.org_id}/invoices/{tenant.invoice_id}/payment-link"
    first = client.post(url, headers=tenant.headers, json={})
    second = client.post(url, headers=tenant.headers, json={})
    assert first.status_code == second.status_code == 200
    assert first.json()["created"] is True and second.json()["created"] is False
    assert first.json()["link"]["id"] == second.json()["link"]["id"]
    assert first.json()["link"]["amount_paise"] == 150_000
    assert [c for c in fake.calls if c[0] == "create"].__len__() == 1
    assert client.post(url, headers=tenant.headers,
                       json={"amount_paise": 1}).status_code == 422  # client amounts refused


def test_concurrent_link_requests_create_one_active_link(factory, fake):
    with factory() as session:
        tenant = make_tenant(session, 50_000)
    barrier = threading.Barrier(4)
    results = []

    def worker():
        with factory() as session:
            barrier.wait()
            link, created = create_or_reuse_link(session, tenant.org_id, tenant.invoice_id,
                                                 client_factory=fake)
            session.commit()
            results.append((link.id, created))

    threads = [threading.Thread(target=worker) for _ in range(4)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert len({r[0] for r in results}) == 1 and sum(r[1] for r in results) == 1


def test_interrupted_creation_adopts_existing_provider_link(db, fake):
    tenant = make_tenant(db, 20_000)
    link = new_link(db, tenant, fake)
    # Simulate a crash after Razorpay created the link but before our commit.
    db.delete(link)
    db.commit()
    adopted = new_link(db, tenant, fake)
    assert adopted.provider_link_id == link.provider_link_id
    assert ("find", link.reference_id) in fake.calls


def test_link_rules_draft_paid_and_minimum(db, fake):
    from app.services.payment_links import PaymentLinkError
    draft = make_tenant(db, 10_000, status="draft")
    with pytest.raises(PaymentLinkError, match="issued"):
        create_or_reuse_link(db, draft.org_id, draft.invoice_id, client_factory=fake)
    db.rollback()
    tiny = make_tenant(db, 99)
    with pytest.raises(PaymentLinkError, match="minimum"):
        create_or_reuse_link(db, tiny.org_id, tiny.invoice_id, client_factory=fake)
    db.rollback()


def test_adjustment_replaces_outdated_link_and_cancels_at_provider(db, fake, factory, handlers):
    tenant = make_tenant(db, 100_000)
    old = new_link(db, tenant, fake)
    adjustment = FinancialAdjustment(organization_id=tenant.org_id, invoice_id=tenant.invoice_id,
                                     amount_paise=-10_000, reason="Approved discount")
    db.add(adjustment)
    db.flush()
    approve_adjustment(db, tenant.org_id, adjustment.id, tenant.user_id)
    db.commit()
    db.refresh(old)
    assert old.status == "cancel_pending"
    cancel = db.scalar(select(OutboxEvent).where(OutboxEvent.aggregate_id == old.id))
    assert outbox_service.process_event(factory, cancel.id, handlers) == "processed"
    db.refresh(old)
    assert old.status == "cancelled" and fake.links[old.provider_link_id]["status"] == "cancelled"
    replacement = new_link(db, tenant, fake)
    assert replacement.id != old.id and replacement.amount_paise == 90_000


def test_staff_cancel_endpoint(client, db, fake):
    tenant = make_tenant(db, 30_000)
    link = new_link(db, tenant, fake)
    url = f"/api/v1/organizations/{tenant.org_id}/payment-links/{link.id}/cancel"
    assert client.post(url, headers=tenant.headers).json()["status"] == "cancel_pending"
    assert client.post(url, headers=tenant.headers).status_code == 409


# --- event processing --------------------------------------------------------------------

def test_partial_then_full_payment(db, fake, factory, handlers):
    tenant = make_tenant(db, 100_000)
    link = new_link(db, tenant, fake)
    p1 = fake.pay(link.provider_link_id, 40_000)
    event_id, status = deliver(factory, handlers, link_event(
        "payment_link.partially_paid", fake.links[link.provider_link_id], p1))
    assert status == "processed"
    balance = invoice_balance(db, tenant.org_id, tenant.invoice_id)
    assert (balance.outstanding_paise, balance.payment_status) == (60_000, "partially_paid")
    db.refresh(link)
    assert link.status == "partially_paid" and link.amount_paid_paise == 40_000
    p2 = fake.pay(link.provider_link_id, 60_000, method="card")
    deliver(factory, handlers, link_event("payment_link.paid",
                                          fake.links[link.provider_link_id], p2))
    db.expire_all()
    balance = invoice_balance(db, tenant.org_id, tenant.invoice_id)
    assert (balance.outstanding_paise, balance.payment_status) == (0, "paid")
    payments = payments_for(db, tenant.org_id)
    assert sorted(p.amount_paise for p in payments) == [40_000, 60_000]
    assert all(p.status == "confirmed" and p.settlement_status == "unsettled"
               and p.verification_source == "signed_webhook" for p in payments)
    assert db.scalar(select(func.count()).select_from(PaymentReceipt)
                     .where(PaymentReceipt.organization_id == tenant.org_id)) == 2
    actions = set(db.scalars(select(AuditLog.action).where(AuditLog.organization_id
                                                           == tenant.org_id)))
    assert {"payment.recorded", "allocation.created", "payment_link.created"} <= actions
    webhook = db.get(WebhookEvent, event_id)
    assert webhook.status == "processed" and webhook.organization_id == tenant.org_id


def test_duplicate_delivery_and_reprocessing_create_one_payment(db, fake, factory, handlers):
    tenant = make_tenant(db, 10_000)
    link = new_link(db, tenant, fake)
    payment = fake.pay(link.provider_link_id, 10_000)
    body = link_event("payment_link.paid", fake.links[link.provider_link_id], payment)
    event_id = uid("evt")
    webhook_id, _ = deliver(factory, handlers, body, event_id)
    assert ingest(factory, body, event_id).duplicate is True
    outbox_id = outbox_for(db, webhook_id).id
    assert outbox_service.process_event(factory, outbox_id, handlers) == "processed"
    assert len(payments_for(db, tenant.org_id)) == 1


def test_different_events_for_same_payment_deduplicated(db, fake, factory, handlers):
    tenant = make_tenant(db, 25_000)
    link = new_link(db, tenant, fake)
    payment = fake.pay(link.provider_link_id, 25_000)
    # payment.captured arrives first; link order_id is unknown locally -> resolved via notes.
    _, status = deliver(factory, handlers, captured_event(payment))
    assert status == "processed"
    deliver(factory, handlers, link_event("payment_link.paid",
                                          fake.links[link.provider_link_id], payment))
    payments = payments_for(db, tenant.org_id)
    assert len(payments) == 1
    assert db.scalar(select(func.sum(PaymentAllocation.amount_paise))
                     .where(PaymentAllocation.payment_id == payments[0].id)) == 25_000


def test_unlinked_capture_kept_for_review_then_superseded(db, fake, factory, handlers):
    tenant = make_tenant(db, 25_000)
    link = new_link(db, tenant, fake)
    payment = fake.pay(link.provider_link_id, 25_000)
    stray = dict(payment, notes={})  # no hints: cannot be routed yet
    webhook_id, status = deliver(factory, handlers, captured_event(stray))
    assert status == "processed"
    db.expire_all()
    assert db.get(WebhookEvent, webhook_id).status == "needs_review"
    deliver(factory, handlers, link_event("payment_link.paid",
                                          fake.links[link.provider_link_id], payment))
    db.expire_all()
    assert db.get(WebhookEvent, webhook_id).status == "superseded"
    assert len(payments_for(db, tenant.org_id)) == 1


def test_unknown_link_event_stored_for_review(db, factory, handlers):
    link = {"id": uid("plink"), "status": "paid", "amount": 100, "amount_paid": 100}
    webhook_id, status = deliver(factory, handlers, link_event("payment_link.paid", link, {
        "id": uid("pay"), "amount": 100, "status": "captured", "order_id": uid("order")}))
    db.expire_all()
    event = db.get(WebhookEvent, webhook_id)
    assert status == "processed" and event.status == "needs_review" and event.payload


def test_out_of_order_events_never_regress_state(db, fake, factory, handlers):
    tenant = make_tenant(db, 50_000)
    link = new_link(db, tenant, fake)
    p1 = fake.pay(link.provider_link_id, 20_000)
    partial_snapshot = dict(fake.links[link.provider_link_id])
    p2 = fake.pay(link.provider_link_id, 30_000)
    paid_snapshot = dict(fake.links[link.provider_link_id])
    deliver(factory, handlers, link_event("payment_link.paid", paid_snapshot, p2))
    deliver(factory, handlers, link_event("payment_link.partially_paid", partial_snapshot, p1))
    deliver(factory, handlers, link_event("payment_link.cancelled",
                                          dict(paid_snapshot, status="cancelled")))
    db.refresh(link)
    assert link.status == "paid" and link.amount_paid_paise == 50_000
    assert invoice_balance(db, tenant.org_id, tenant.invoice_id).outstanding_paise == 0
    assert len(payments_for(db, tenant.org_id)) == 2


def test_link_state_machine():
    assert next_link_status("paid", "partially_paid") == "paid"
    assert next_link_status("paid", "expired") == "paid"
    assert next_link_status("partially_paid", "created") == "partially_paid"
    assert next_link_status("created", "expired") == "expired"
    assert next_link_status("expired", "paid") == "paid"
    assert next_link_status("cancel_pending", "cancelled") == "cancelled"


def test_expired_event_updates_link(db, fake, factory, handlers):
    tenant = make_tenant(db, 5_000)
    link = new_link(db, tenant, fake)
    deliver(factory, handlers, link_event("payment_link.expired",
                                          dict(fake.links[link.provider_link_id],
                                               status="expired")))
    db.refresh(link)
    assert link.status == "expired"


def test_overpayment_recorded_as_unapplied_requiring_review(db, fake, factory, handlers):
    tenant = make_tenant(db, 60_000)
    link = new_link(db, tenant, fake)
    # An external payment reduces the balance while the old link is still payable.
    db.add(Payment(organization_id=tenant.org_id, customer_id=tenant.customer_id,
                   amount_paise=50_000, method="bank", status="confirmed",
                   external_reference=uid("utr")))
    db.flush()
    bank = db.scalar(select(Payment).where(Payment.organization_id == tenant.org_id))
    from app.services.allocations import allocate_payment
    allocate_payment(db, tenant.org_id, bank.id, tenant.invoice_id, 50_000)
    db.commit()
    paid = fake.pay(link.provider_link_id, 60_000)
    deliver(factory, handlers, link_event("payment_link.paid",
                                          fake.links[link.provider_link_id], paid))
    db.expire_all()
    razorpay = db.scalar(select(Payment).where(Payment.provider_payment_id == paid["id"]))
    assert razorpay.requires_review and "Unapplied 50000" in razorpay.review_reason
    assert unapplied_paise(db, razorpay) == 50_000
    balance = invoice_balance(db, tenant.org_id, tenant.invoice_id)
    assert balance.outstanding_paise == 0 and balance.allocated_paise == 60_000


def test_payment_on_void_invoice_is_not_allocated(db, fake, factory, handlers):
    tenant = make_tenant(db, 10_000)
    link = new_link(db, tenant, fake)
    db.get(Invoice, tenant.invoice_id).status = "void"
    db.commit()
    paid = fake.pay(link.provider_link_id, 10_000)
    deliver(factory, handlers, link_event("payment_link.paid",
                                          fake.links[link.provider_link_id], paid))
    payment = payments_for(db, tenant.org_id)[0]
    assert payment.requires_review and unapplied_paise(db, payment) == 10_000


def test_concurrent_payments_never_over_allocate(factory, fake, handlers):
    with factory() as session:
        tenant = make_tenant(session, 100_000)
        link = new_link(session, tenant, fake)
    # Two customers pay the full amount at once (stale link / concurrent payments).
    p1 = fake.pay(link.provider_link_id, 100_000)
    p2 = fake.pay(link.provider_link_id, 100_000)
    snapshot = dict(fake.links[link.provider_link_id])
    ids = [ingest(factory, link_event("payment_link.paid", snapshot, p)).webhook_event_id
           for p in (p1, p2)]
    with factory() as session:
        outbox_ids = [outbox_for(session, i).id for i in ids]
    barrier = threading.Barrier(2)
    results = []

    def worker(outbox_id):
        barrier.wait()
        results.append(outbox_service.process_event(factory, outbox_id, handlers))

    threads = [threading.Thread(target=worker, args=(o,)) for o in outbox_ids]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert results == ["processed", "processed"]
    with factory() as session:
        assert outstanding_paise(session, tenant.org_id, tenant.invoice_id) == 0
        allocated = session.scalar(select(func.sum(PaymentAllocation.amount_paise))
                                   .where(PaymentAllocation.invoice_id == tenant.invoice_id,
                                          PaymentAllocation.status == "active"))
        assert allocated == 100_000
        payments = session.scalars(select(Payment).where(Payment.organization_id
                                                         == tenant.org_id)).all()
        assert sum(unapplied_paise(session, p) for p in payments) == 100_000
        assert sum(p.requires_review for p in payments) == 1


def test_concurrent_events_for_same_payment_record_once(factory, fake, handlers):
    with factory() as session:
        tenant = make_tenant(session, 40_000)
        link = new_link(session, tenant, fake)
    payment = fake.pay(link.provider_link_id, 40_000)
    bodies = [link_event("payment_link.paid", fake.links[link.provider_link_id], payment),
              captured_event(payment)]
    ids = [ingest(factory, b).webhook_event_id for b in bodies]
    with factory() as session:
        outbox_ids = [outbox_for(session, i).id for i in ids]
    barrier = threading.Barrier(2)

    def worker(outbox_id):
        barrier.wait()
        outbox_service.process_event(factory, outbox_id, handlers)

    threads = [threading.Thread(target=worker, args=(o,)) for o in outbox_ids]
    [t.start() for t in threads]
    [t.join() for t in threads]
    with factory() as session:
        assert session.scalar(select(func.count()).select_from(Payment).where(
            Payment.provider_payment_id == payment["id"])) == 1
        assert outstanding_paise(session, tenant.org_id, tenant.invoice_id) == 0


# --- outbox delivery, failures, retries, replay ------------------------------------------

def test_redis_unavailable_keeps_events_pending_until_dispatch_succeeds(db, fake, factory,
                                                                        handlers):
    tenant = make_tenant(db, 10_000)
    link = new_link(db, tenant, fake)
    paid = fake.pay(link.provider_link_id, 10_000)
    result = ingest(factory, link_event("payment_link.paid",
                                        fake.links[link.provider_link_id], paid))
    outbox_id = outbox_for(db, result.webhook_event_id).id

    def broken(event):
        raise ConnectionError("redis down")

    outbox_service.dispatch_pending(factory, broken)
    db.expire_all()
    assert db.get(OutboxEvent, outbox_id).status == "pending"
    published = []
    outbox_service.dispatch_pending(factory, lambda e: published.append(e.id))
    db.expire_all()
    assert outbox_id in published and db.get(OutboxEvent, outbox_id).status == "published"
    assert outbox_service.process_event(factory, outbox_id, handlers) == "processed"
    assert len(payments_for(db, tenant.org_id)) == 1


def test_lost_message_or_dead_worker_is_recovered(db, fake, factory, handlers):
    tenant = make_tenant(db, 10_000)
    link = new_link(db, tenant, fake)
    paid = fake.pay(link.provider_link_id, 10_000)
    result = ingest(factory, link_event("payment_link.paid",
                                        fake.links[link.provider_link_id], paid))
    outbox_id = outbox_for(db, result.webhook_event_id).id
    outbox_service.dispatch_pending(factory, lambda e: None)  # message then lost
    event = db.get(OutboxEvent, outbox_id)
    event.published_at = datetime.now(UTC) - timedelta(hours=1)
    db.commit()
    republished = []
    outbox_service.dispatch_pending(factory, lambda e: republished.append(e.id))
    assert outbox_id in republished
    assert outbox_service.process_event(factory, outbox_id, handlers) == "processed"


def test_bounded_retries_backoff_dead_letter_and_replay(db, fake, factory):
    tenant = make_tenant(db, 10_000)
    link = new_link(db, tenant, fake)
    paid = fake.pay(link.provider_link_id, 10_000)
    result = ingest(factory, link_event("payment_link.paid",
                                        fake.links[link.provider_link_id], paid))
    outbox = outbox_for(db, result.webhook_event_id)
    outbox.max_attempts = 3
    db.commit()

    def failing(session, event):
        raise TimeoutError("database briefly unavailable")

    flaky = {outbox_service.TOPIC_RAZORPAY_WEBHOOK: failing}
    assert outbox_service.process_event(factory, outbox.id, flaky) == "retry"
    db.expire_all()
    first = db.get(OutboxEvent, outbox.id)
    assert first.attempts == 1 and first.next_attempt_at > datetime.now(UTC)
    assert outbox_service.process_event(factory, outbox.id, flaky) == "retry"
    assert outbox_service.process_event(factory, outbox.id, flaky) == "dead"
    db.expire_all()
    assert db.get(WebhookEvent, result.webhook_event_id).status == "failed"
    assert len(payments_for(db, tenant.org_id)) == 0
    outbox_service.replay_webhook_event(db, result.webhook_event_id)
    db.commit()
    assert outbox_service.process_event(factory, outbox.id, build_handlers(fake)) == "processed"
    assert len(payments_for(db, tenant.org_id)) == 1


def test_backoff_is_exponential_and_capped():
    values = [outbox_service.backoff_seconds(n, base=5, cap=60, rng=lambda: 1.0)
              for n in range(1, 7)]
    assert values == [5, 10, 20, 40, 60, 60]
    assert outbox_service.backoff_seconds(3, base=5, cap=60, rng=lambda: 0.0) == 10


def test_replay_endpoint_requires_admin_and_tenant(client, db, fake, factory, handlers):
    tenant = make_tenant(db, 10_000, role="owner")
    link = new_link(db, tenant, fake)
    stray = dict(fake.pay(link.provider_link_id, 10_000), notes={})
    webhook_id, _ = deliver(factory, handlers, captured_event(stray))
    with factory() as session:
        session.get(WebhookEvent, webhook_id).organization_id = tenant.org_id
        session.commit()
    other = make_tenant(db, 10_000, role="owner")
    staff = make_tenant(db, 10_000, role="staff")
    url = f"/api/v1/organizations/{{org}}/webhook-events/{webhook_id}/replay"
    assert client.post(url.format(org=other.org_id), headers=other.headers).status_code == 404
    assert client.post(url.format(org=staff.org_id), headers=staff.headers).status_code == 403
    response = client.post(url.format(org=tenant.org_id), headers=tenant.headers)
    assert response.status_code == 200 and response.json()["status"] == "received"


# --- refunds -----------------------------------------------------------------------------

def test_refund_out_of_order_then_reverses_allocation(db, fake, factory, handlers):
    tenant = make_tenant(db, 30_000)
    link = new_link(db, tenant, fake)
    paid = fake.pay(link.provider_link_id, 30_000)
    refund_body = refund_event(paid, 10_000)
    early_id, status = deliver(factory, handlers, refund_body)
    assert status == "retry"  # refund before payment: retried later, not dropped
    deliver(factory, handlers, link_event("payment_link.paid",
                                          fake.links[link.provider_link_id], paid))
    assert outbox_service.process_event(factory, outbox_for(db, early_id).id,
                                        handlers) == "processed"
    # Duplicate refund (new event ID, same refund ID) is a no-op.
    deliver(factory, handlers, refund_body)
    db.expire_all()
    payment = db.scalar(select(Payment).where(Payment.provider_payment_id == paid["id"]))
    assert payment.refunded_paise == 10_000 and payment.status == "confirmed"
    assert invoice_balance(db, tenant.org_id, tenant.invoice_id).outstanding_paise == 10_000
    statuses = sorted((a.status, a.amount_paise) for a in db.scalars(
        select(PaymentAllocation).where(PaymentAllocation.payment_id == payment.id)))
    assert statuses == [("active", 20_000), ("reversed", 30_000)]
    deliver(factory, handlers, refund_event(paid, 20_000))
    db.expire_all()
    payment = db.get(Payment, payment.id)
    assert payment.status == "refunded" and payment.refunded_paise == 30_000
    assert invoice_balance(db, tenant.org_id, tenant.invoice_id).outstanding_paise == 30_000


# --- receipts, balances, history, tenancy ------------------------------------------------

def test_receipt_generation_is_idempotent(client, db, fake, factory, handlers):
    tenant = make_tenant(db, 12_345)
    link = new_link(db, tenant, fake)
    paid = fake.pay(link.provider_link_id, 12_345)
    deliver(factory, handlers, link_event("payment_link.paid",
                                          fake.links[link.provider_link_id], paid))
    payment = payments_for(db, tenant.org_id)[0]
    assert ensure_receipt(db, payment).id == ensure_receipt(db, payment).id
    url = f"/api/v1/organizations/{tenant.org_id}/payments/{payment.id}/receipt"
    a = client.post(url, headers=tenant.headers).json()
    b = client.post(url, headers=tenant.headers).json()
    got = client.get(url, headers=tenant.headers).json()
    assert a["id"] == b["id"] == got["id"]
    snap = got["snapshot"]
    assert snap["amount_paise"] == 12_345 and snap["transaction_reference"] == paid["id"]
    assert snap["method_detail"] == "upi" and snap["settlement_status"] == "unsettled"
    assert snap["allocations"][0]["amount_paise"] == 12_345


def test_staff_history_balance_and_settlement_distinction(client, db, fake, factory, handlers):
    tenant = make_tenant(db, 80_000)
    link = new_link(db, tenant, fake)
    paid = fake.pay(link.provider_link_id, 30_000)
    deliver(factory, handlers, link_event("payment_link.partially_paid",
                                          fake.links[link.provider_link_id], paid))
    base = f"/api/v1/organizations/{tenant.org_id}"
    balance = client.get(f"{base}/invoices/{tenant.invoice_id}/balance",
                         headers=tenant.headers).json()
    assert balance["outstanding_paise"] == 50_000 and balance["payment_status"] == "partially_paid"
    history = client.get(f"{base}/invoices/{tenant.invoice_id}/payments",
                         headers=tenant.headers).json()
    assert len(history) == 1 and history[0]["counts_as_bank_cash"] is False
    assert history[0]["settlement_status"] == "unsettled"
    listing = client.get(f"{base}/payments", headers=tenant.headers).json()
    assert len(listing["items"]) == 1
    links = client.get(f"{base}/invoices/{tenant.invoice_id}/payment-links",
                       headers=tenant.headers).json()
    assert links[0]["status"] == "partially_paid"
    assert client.get(f"{base}/payment-links/{link.id}",
                      headers=tenant.headers).json()["amount_paid_paise"] == 30_000


def test_tenant_isolation_for_staff_routes(client, db, fake):
    tenant = make_tenant(db, 10_000)
    other = make_tenant(db, 10_000)
    link = new_link(db, tenant, fake)
    foreign = f"/api/v1/organizations/{other.org_id}"
    own = f"/api/v1/organizations/{tenant.org_id}"
    # Member of another org cannot reach this org's data through their own org path...
    assert client.get(f"{foreign}/invoices/{tenant.invoice_id}/balance",
                      headers=other.headers).status_code == 404
    assert client.get(f"{foreign}/payment-links/{link.id}",
                      headers=other.headers).status_code == 404
    assert client.post(f"{foreign}/invoices/{tenant.invoice_id}/payment-link",
                       headers=other.headers, json={}).status_code == 404
    # ...nor through this org's path.
    assert client.get(f"{own}/payments", headers=other.headers).status_code == 404
    assert client.get(f"{own}/payments").status_code == 401


def test_sync_fallback_uses_authenticated_api(client, db, fake, monkeypatch):
    fake_credentials(monkeypatch)
    monkeypatch.setattr("app.services.payment_processing.get_razorpay_client", fake)
    monkeypatch.setattr("app.api.v1.payments.build_handlers", lambda f: build_handlers(fake))
    tenant = make_tenant(db, 20_000)
    link = new_link(db, tenant, fake)
    paid = fake.pay(link.provider_link_id, 20_000)
    url = f"/api/v1/organizations/{tenant.org_id}/payment-links/{link.id}/sync"
    first = client.post(url, params={"process_inline": True}, headers=tenant.headers).json()
    again = client.post(url, params={"process_inline": True}, headers=tenant.headers).json()
    assert first["processing"] == "processed" and again["duplicate"] is True
    payment = payments_for(db, tenant.org_id)[0]
    assert payment.provider_payment_id == paid["id"]
    assert payment.verification_source == "razorpay_api"
    assert ("fetch_payment", paid["id"]) in fake.calls


def test_api_verification_rejects_amount_mismatch(db, fake, factory, monkeypatch):
    fake_credentials(monkeypatch)
    tenant = make_tenant(db, 20_000)
    link = new_link(db, tenant, fake)
    paid = fake.pay(link.provider_link_id, 20_000)
    forged = dict(paid, amount=19_000)  # signed payload disagrees with the API record
    webhook_id, status = deliver(factory, build_handlers(fake), link_event(
        "payment_link.paid", fake.links[link.provider_link_id], forged))
    db.expire_all()
    assert status == "dead" and db.get(WebhookEvent, webhook_id).status == "needs_review"
    assert payments_for(db, tenant.org_id) == []


def test_unique_outbox_handler_missing_topic_is_dead(factory, db):
    with factory() as session:
        event = outbox_service.enqueue(session, "unknown.topic", uuid4(), {})
        session.commit()
        event_id = event.id
    assert outbox_service.process_event(factory, event_id, {}) == "dead"
