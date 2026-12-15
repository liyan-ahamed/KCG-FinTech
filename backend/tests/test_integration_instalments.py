"""Phase 3 + Phase 4 together: instalment links paid through verified Razorpay webhooks.

Razorpay is simulated with the in-memory fake and locally signed events.
"""

from datetime import timedelta

import pytest
from sqlalchemy import select

from app.db.session import get_session_factory
from app.models import InstalmentSchedule, Payment, PaymentAgreement, RazorpayPaymentLink
from app.services import outbox as outbox_service
from app.services.allocations import allocate_payment, outstanding_paise
from app.services.common import business_today, now
from app.services.payment_links import PaymentLinkError, create_or_reuse_link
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


def deliver(factory, handlers, body):
    with factory() as session:
        result = ingest_event(session, provider="razorpay", provider_event_id=uid("evt"),
                              body=body)
        session.commit()
        outbox_id = outbox_for(session, result.webhook_event_id).id
    return outbox_service.process_event(factory, outbox_id, handlers)


def active_instalment_plan(session, tenant, amounts=(40_000, 60_000)):
    today = business_today()
    agreement = PaymentAgreement(
        organization_id=tenant.org_id, invoice_id=tenant.invoice_id, kind="instalment",
        status="accepted", proposed_by_type="customer", payable_paise=sum(amounts),
        customer_decision="accepted", business_decision="accepted",
        accepted_at=now() - timedelta(minutes=1),
        proposed_schedule=[{"due_date": str(today + timedelta(days=7 * (i + 1))),
                            "amount_paise": a} for i, a in enumerate(amounts)])
    session.add(agreement)
    session.flush()
    rows = [InstalmentSchedule(organization_id=tenant.org_id, agreement_id=agreement.id,
                               invoice_id=tenant.invoice_id, sequence=i + 1,
                               due_date=today + timedelta(days=7 * (i + 1)), amount_paise=a,
                               paid_paise=0, status="pending")
            for i, a in enumerate(amounts)]
    session.add_all(rows)
    session.commit()
    return agreement, rows


def test_instalment_link_paid_by_webhook_settles_instalment():
    factory = get_session_factory()
    fake = FakeRazorpay()
    handlers = build_handlers(fake)
    with factory() as session:
        tenant = make_tenant(session)
        agreement, rows = active_instalment_plan(session, tenant)
        # Full-invoice links are refused while the agreement governs collection.
        with pytest.raises(PaymentLinkError):
            create_or_reuse_link(session, tenant.org_id, tenant.invoice_id, client_factory=fake)
        session.rollback()
        link, created = create_or_reuse_link(session, tenant.org_id, tenant.invoice_id,
                                             accept_partial=False, instalment_id=rows[0].id,
                                             client_factory=fake)
        session.commit()
        assert created and link.purpose == "instalment" and link.amount_paise == 40_000
        provider = fake.links[link.provider_link_id]
        assert provider["notes"]["instalment_id"] == str(rows[0].id)
        link_id = link.id

    payment = fake.pay(provider["id"], 40_000)
    assert deliver(factory, handlers, link_event("payment_link.paid", provider, payment)) \
        == "processed"

    with factory() as session:
        link = session.get(RazorpayPaymentLink, link_id)
        first, second = session.scalars(select(InstalmentSchedule).where(
            InstalmentSchedule.agreement_id == agreement.id)
            .order_by(InstalmentSchedule.sequence)).all()
        assert link.status == "paid"
        assert (first.status, first.paid_paise) == ("paid", 40_000)
        assert second.status == "pending"
        assert outstanding_paise(session, tenant.org_id, tenant.invoice_id) == 60_000
        # The next instalment can now be collected.
        nxt, created = create_or_reuse_link(session, tenant.org_id, tenant.invoice_id,
                                            accept_partial=False, instalment_id=second.id,
                                            client_factory=fake)
        session.commit()
        assert created and nxt.amount_paise == 60_000


def test_instalment_link_retired_when_balance_changes():
    factory = get_session_factory()
    fake = FakeRazorpay()
    with factory() as session:
        tenant = make_tenant(session)
        _, rows = active_instalment_plan(session, tenant)
        link, _ = create_or_reuse_link(session, tenant.org_id, tenant.invoice_id,
                                       accept_partial=False, instalment_id=rows[1].id,
                                       client_factory=fake)
        session.commit()
        assert link.amount_paise == 60_000
        # An external payment of 50,000 leaves 50,000 outstanding: the 60,000 instalment
        # link would now over-collect, so it is retired rather than left payable.
        payment = Payment(organization_id=tenant.org_id, customer_id=tenant.customer_id,
                          amount_paise=50_000, method="bank", status="confirmed",
                          external_reference=uid("neft"))
        session.add(payment)
        session.flush()
        allocate_payment(session, tenant.org_id, payment.id, tenant.invoice_id, 50_000)
        from app.services.payment_links import invalidate_stale_links
        invalidate_stale_links(session, tenant.org_id, tenant.invoice_id)
        session.commit()
        session.refresh(link)
        assert link.status == "cancel_pending"
        # A fresh link asks for what is actually still due on that instalment.
        again, created = create_or_reuse_link(session, tenant.org_id, tenant.invoice_id,
                                              accept_partial=False, instalment_id=rows[1].id,
                                              client_factory=fake)
        session.commit()
        assert created and again.amount_paise == 50_000
