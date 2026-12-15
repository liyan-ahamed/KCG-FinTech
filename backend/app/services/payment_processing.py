"""Asynchronous Razorpay event processing. Runs inside the outbox transaction.

Idempotency layers: unique provider event ID (ingest), unique provider payment ID
(payments), unique provider refund ID (refunds), monotonic link states (ordering), and the
invoice row lock (serializes concurrent payments against one balance).
"""

import logging
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.integrations.razorpay.client import (
    RazorpayClient,
    RazorpayNotConfigured,
    get_razorpay_client,
)
from app.models import (
    Invoice,
    OutboxEvent,
    Payment,
    PaymentAllocation,
    PaymentRefund,
    RazorpayPaymentLink,
    WebhookEvent,
)
from app.services.allocations import allocate_payment, outstanding_paise
from app.services.audit import audit
from app.services.balances import allocated_from_payment
from app.services.outbox import (
    TOPIC_RAZORPAY_CANCEL_LINK,
    TOPIC_RAZORPAY_WEBHOOK,
    Handler,
    PermanentEventError,
    RetryLater,
)
from app.services.payment_links import (
    apply_provider_link_state,
    invalidate_stale_links,
    lock_invoice,
    process_cancel_request,
)
from app.services.receipts import ensure_receipt
from app.services.transitions import require_transition

logger = logging.getLogger(__name__)

LINK_PAYMENT_EVENTS = {"payment_link.paid", "payment_link.partially_paid"}
LINK_TERMINAL_EVENTS = {"payment_link.cancelled", "payment_link.expired"}
SYNC_EVENT = "payment_link.synced"
HANDLED_EVENTS = LINK_PAYMENT_EVENTS | LINK_TERMINAL_EVENTS | {
    "payment.captured", "refund.processed", SYNC_EVENT}

ClientFactory = Callable[[], RazorpayClient]


class PaymentNotCaptured(RetryLater):
    pass


@dataclass(frozen=True)
class VerifiedPayment:
    id: str
    amount_paise: int
    method: str | None
    order_id: str | None
    captured_at: datetime | None
    source: str


def entity(payload: dict, name: str) -> dict:
    return ((payload.get("payload") or {}).get(name) or {}).get("entity") or {}


def extract_payment_id(body: dict) -> str | None:
    payment = entity(body, "payment")
    if payment.get("id"):
        return str(payment["id"])
    refund = entity(body, "refund")
    return str(refund["payment_id"]) if refund.get("payment_id") else None


def verify_payment(raw: dict, client_factory: ClientFactory, *, require_api: bool = False
                   ) -> VerifiedPayment:
    """Confirm captured status, INR currency and amount. Prefer the authenticated API."""
    settings = get_settings()
    payment_id = raw.get("id") or raw.get("payment_id")
    if not payment_id:
        raise PermanentEventError("Event has no payment identifier")
    use_api = require_api or (settings.razorpay_verify_payments
                              and settings.razorpay_credentials() is not None)
    if use_api:
        if settings.razorpay_credentials() is None:
            raise RazorpayNotConfigured("Razorpay credentials required to verify this payment")
        with client_factory() as client:
            data = client.fetch_payment(payment_id)
        source = "razorpay_api"
        if raw.get("amount") is not None and int(raw["amount"]) != int(data.get("amount", -1)):
            raise PermanentEventError("Payment amount differs from Razorpay API record")
    else:
        data = raw
        source = "signed_webhook"
    status = data.get("status")
    captured = status == "captured" or (status == "refunded" and data.get("captured"))
    if status == "authorized":
        raise PaymentNotCaptured("Payment authorized but not yet captured")
    if not captured:
        raise PermanentEventError(f"Payment status is {status!r}, not captured")
    if (data.get("currency") or "INR") != "INR":
        raise PermanentEventError("Only INR payments are supported")
    amount = int(data.get("amount") or 0)
    if amount <= 0:
        raise PermanentEventError("Payment amount must be positive")
    created = data.get("captured_at") or data.get("created_at")
    return VerifiedPayment(id=str(data.get("id") or payment_id), amount_paise=amount,
                           method=data.get("method"), order_id=data.get("order_id"),
                           captured_at=datetime.fromtimestamp(int(created), UTC) if created else None,
                           source=source)


def _resolve_link_by_provider_id(session: Session, provider_link_id: str | None
                                 ) -> RazorpayPaymentLink | None:
    if not provider_link_id:
        return None
    return session.scalar(select(RazorpayPaymentLink)
                          .where(RazorpayPaymentLink.provider_link_id == provider_link_id))


def _resolve_link_for_payment(session: Session, payment: dict) -> RazorpayPaymentLink | None:
    if payment.get("order_id"):
        link = session.scalar(select(RazorpayPaymentLink)
                              .where(RazorpayPaymentLink.provider_order_id == payment["order_id"]))
        if link is not None:
            return link
    notes = payment.get("notes") or {}
    if isinstance(notes, dict) and notes.get("cashbridge_link_ref"):
        link = session.scalar(select(RazorpayPaymentLink)
                              .where(RazorpayPaymentLink.reference_id
                                     == str(notes["cashbridge_link_ref"])))
        # Notes are only a hint: they must agree with the link's own tenant and invoice.
        if link is not None and str(link.organization_id) == str(notes.get("organization_id")) \
                and str(link.invoice_id) == str(notes.get("invoice_id")):
            return link
    return None


def _lock_link(session: Session, link: RazorpayPaymentLink) -> tuple[Invoice, RazorpayPaymentLink]:
    invoice = lock_invoice(session, link.organization_id, link.invoice_id)
    session.refresh(link, with_for_update=True)
    return invoice, link


def existing_payment(session: Session, provider_payment_id: str) -> Payment | None:
    return session.scalar(select(Payment).where(Payment.provider == "razorpay",
                                                Payment.provider_payment_id == provider_payment_id))


def record_link_payment(session: Session, link: RazorpayPaymentLink, invoice: Invoice,
                        verified: VerifiedPayment) -> tuple[Payment, bool]:
    """Create and allocate a Razorpay payment once. Caller holds invoice and link locks."""
    payment = existing_payment(session, verified.id)
    if payment is not None:
        if payment.organization_id != link.organization_id:
            raise PermanentEventError("Provider payment already recorded for another tenant")
        return payment, False
    payment = Payment(organization_id=link.organization_id, customer_id=invoice.customer_id,
                      amount_paise=verified.amount_paise, status="confirmed", method="razorpay",
                      provider="razorpay", provider_payment_id=verified.id,
                      payment_link_id=link.id, provider_order_id=verified.order_id,
                      method_detail=(verified.method or None) and verified.method[:30],
                      captured_at=verified.captured_at, settlement_status="unsettled",
                      verification_source=verified.source, refunded_paise=0)
    try:
        with session.begin_nested():
            session.add(payment)
            session.flush()
    except IntegrityError:
        # Another transaction recorded the same provider payment first.
        payment = existing_payment(session, verified.id)
        if payment is None:
            raise
        return payment, False
    audit(session, payment.organization_id, "payment.recorded", "payment", payment.id,
          after={"amount_paise": payment.amount_paise, "provider_payment_id": verified.id,
                 "payment_link_id": str(link.id), "verification_source": verified.source})
    balance = outstanding_paise(session, invoice.organization_id, invoice.id)
    apply = min(payment.amount_paise, balance) if invoice.status == "issued" and balance > 0 else 0
    if apply > 0:
        allocation = allocate_payment(session, invoice.organization_id, payment.id, invoice.id,
                                      apply)
        audit(session, payment.organization_id, "allocation.created", "payment_allocation",
              allocation.id, after={"payment_id": str(payment.id), "invoice_id": str(invoice.id),
                                    "amount_paise": apply})
    excess = payment.amount_paise - apply
    if excess > 0:
        reason = ("invoice is not open for payment" if invoice.status != "issued"
                  else "payment exceeds outstanding balance (concurrent payment or outdated link)")
        payment.requires_review = True
        payment.review_reason = f"Unapplied {excess} paise: {reason}"
        audit(session, payment.organization_id, "payment.unapplied_funds", "payment", payment.id,
              after={"unapplied_paise": excess, "reason": reason})
    session.flush()
    ensure_receipt(session, payment)
    # Other events about the same payment that needed review are now resolved.
    session.execute(update(WebhookEvent)
                    .where(WebhookEvent.provider_payment_id == verified.id,
                           WebhookEvent.status == "needs_review")
                    .values(status="superseded", organization_id=payment.organization_id))
    return payment, True


def _needs_review(event: WebhookEvent, reason: str) -> None:
    event.status = "needs_review"
    event.error = reason[:500]
    logger.warning("Webhook event needs review", extra={"error_category": "needs_review"})


def handle_link_payment(session: Session, event: WebhookEvent, client_factory: ClientFactory):
    link_entity = entity(event.payload, "payment_link")
    payment_entity = entity(event.payload, "payment")
    link = _resolve_link_by_provider_id(session, link_entity.get("id"))
    if link is None:
        return _needs_review(event, "Payment link is not known to CashBridge")
    event.organization_id = link.organization_id
    verified = verify_payment(payment_entity, client_factory) if payment_entity else None
    invoice, link = _lock_link(session, link)
    if verified is not None:
        record_link_payment(session, link, invoice, verified)
    apply_provider_link_state(session, link, link_entity, source=event.event_type)
    invalidate_stale_links(session, link.organization_id, invoice.id)
    event.status = "processed"


def handle_link_terminal(session: Session, event: WebhookEvent):
    link_entity = entity(event.payload, "payment_link")
    link = _resolve_link_by_provider_id(session, link_entity.get("id"))
    if link is None:
        return _needs_review(event, "Payment link is not known to CashBridge")
    event.organization_id = link.organization_id
    _, link = _lock_link(session, link)
    apply_provider_link_state(session, link, link_entity, source=event.event_type)
    event.status = "processed"


def handle_payment_captured(session: Session, event: WebhookEvent, client_factory: ClientFactory):
    payment_entity = entity(event.payload, "payment")
    if not payment_entity.get("id"):
        raise PermanentEventError("payment.captured without payment entity")
    recorded = existing_payment(session, payment_entity["id"])
    if recorded is not None:  # deduplicated by provider payment ID
        event.organization_id = recorded.organization_id
        event.status = "processed"
        return
    link = _resolve_link_for_payment(session, payment_entity)
    if link is None:
        # Not silently discarded: kept for review and superseded if a link event books it.
        return _needs_review(event, "Captured payment is not linked to a CashBridge payment link")
    event.organization_id = link.organization_id
    verified = verify_payment(payment_entity, client_factory)
    invoice, link = _lock_link(session, link)
    record_link_payment(session, link, invoice, verified)
    invalidate_stale_links(session, link.organization_id, invoice.id)
    event.status = "processed"


def handle_link_sync(session: Session, event: WebhookEvent, client_factory: ClientFactory):
    """Fallback when webhooks cannot reach us: state fetched from the authenticated API."""
    link_entity = entity(event.payload, "payment_link")
    link = _resolve_link_by_provider_id(session, link_entity.get("id"))
    if link is None:
        raise PermanentEventError("Synced link is not known to CashBridge")
    event.organization_id = link.organization_id
    captured = [p for p in link_entity.get("payments") or [] if p.get("status") == "captured"]
    verified = [verify_payment({"id": p.get("payment_id"), "amount": p.get("amount")},
                               client_factory, require_api=True)
                for p in captured if existing_payment(session, p.get("payment_id", "")) is None]
    invoice, link = _lock_link(session, link)
    for item in verified:
        record_link_payment(session, link, invoice, item)
    apply_provider_link_state(session, link, link_entity, source="sync")
    link.last_synced_at = datetime.now(UTC)
    invalidate_stale_links(session, link.organization_id, invoice.id)
    event.status = "processed"


def handle_refund(session: Session, event: WebhookEvent):
    refund = entity(event.payload, "refund")
    if not refund.get("id") or not refund.get("payment_id"):
        raise PermanentEventError("refund.processed without refund details")
    payment = existing_payment(session, refund["payment_id"])
    if payment is None:
        raise RetryLater("Refund received before its payment was recorded")
    event.organization_id = payment.organization_id
    if session.scalar(select(PaymentRefund).where(PaymentRefund.provider == "razorpay",
                                                  PaymentRefund.provider_refund_id
                                                  == refund["id"])):
        event.status = "processed"
        return
    apply_refund(session, payment, refund["id"], int(refund.get("amount") or 0))
    event.status = "processed"


def apply_refund(session: Session, payment: Payment, provider_refund_id: str, amount: int):
    """Reverse unapplied funds first, then allocations newest-first, keeping history rows."""
    org = payment.organization_id
    allocations = session.scalars(select(PaymentAllocation)
                                  .where(PaymentAllocation.organization_id == org,
                                         PaymentAllocation.payment_id == payment.id,
                                         PaymentAllocation.status == "active")).all()
    invoice_ids = sorted({a.invoice_id for a in allocations})
    for invoice_id in invoice_ids:  # stable lock order across writers
        lock_invoice(session, org, invoice_id)
    session.refresh(payment, with_for_update=True)
    if amount <= 0 or amount > payment.amount_paise - payment.refunded_paise:
        raise PermanentEventError("Refund amount exceeds refundable payment amount")
    used = allocated_from_payment(session, org, payment.id)
    unapplied = payment.amount_paise - payment.refunded_paise - used
    to_reverse = max(amount - unapplied, 0)
    before = {"refunded_paise": payment.refunded_paise, "status": payment.status}
    for allocation in sorted(allocations, key=lambda a: a.created_at, reverse=True):
        if to_reverse <= 0:
            break
        take = min(allocation.amount_paise, to_reverse)
        allocation.status = "reversed"
        audit(session, org, "allocation.reversed", "payment_allocation", allocation.id,
              after={"reason": "refund", "provider_refund_id": provider_refund_id,
                     "amount_paise": allocation.amount_paise})
        if allocation.amount_paise > take:
            remainder = PaymentAllocation(organization_id=org, payment_id=payment.id,
                                          invoice_id=allocation.invoice_id,
                                          amount_paise=allocation.amount_paise - take)
            session.add(remainder)
        to_reverse -= take
    session.add(PaymentRefund(organization_id=org, payment_id=payment.id, provider="razorpay",
                              provider_refund_id=provider_refund_id, amount_paise=amount))
    payment.refunded_paise += amount
    if payment.refunded_paise == payment.amount_paise:
        require_transition("payment", payment.status, "refunded")
        payment.status = "refunded"
    remaining_unapplied = max(unapplied - amount, 0)
    if remaining_unapplied == 0 and payment.requires_review \
            and (payment.review_reason or "").startswith("Unapplied"):
        payment.requires_review = False
        payment.review_reason = None
    session.flush()
    audit(session, org, "payment.refunded", "payment", payment.id, before=before,
          after={"refunded_paise": payment.refunded_paise, "status": payment.status,
                 "provider_refund_id": provider_refund_id})
    for invoice_id in invoice_ids:
        invalidate_stale_links(session, org, invoice_id, reason="Balance changed by refund")


def handle_webhook_event(session: Session, event: WebhookEvent,
                         client_factory: ClientFactory = get_razorpay_client) -> None:
    event_type = event.event_type
    if event_type in LINK_PAYMENT_EVENTS:
        handle_link_payment(session, event, client_factory)
    elif event_type in LINK_TERMINAL_EVENTS:
        handle_link_terminal(session, event)
    elif event_type == "payment.captured":
        handle_payment_captured(session, event, client_factory)
    elif event_type == SYNC_EVENT:
        handle_link_sync(session, event, client_factory)
    elif event_type == "refund.processed":
        handle_refund(session, event)
    else:
        event.status = "ignored"  # stored durably; nothing to book
    event.processed_at = datetime.now(UTC)
    if event.status == "received":
        event.status = "processed"


def build_handlers(client_factory: ClientFactory = get_razorpay_client) -> dict[str, Handler]:
    def webhook(session: Session, outbox: OutboxEvent) -> None:
        event = session.scalar(select(WebhookEvent).where(WebhookEvent.id == outbox.aggregate_id)
                               .with_for_update())
        if event is None:
            raise PermanentEventError("Webhook event row missing")
        if event.status in ("processed", "ignored", "superseded"):
            return
        event.error = None
        handle_webhook_event(session, event, client_factory)

    def cancel(session: Session, outbox: OutboxEvent) -> None:
        process_cancel_request(session, UUID(outbox.payload["payment_link_id"]), client_factory)

    return {TOPIC_RAZORPAY_WEBHOOK: webhook, TOPIC_RAZORPAY_CANCEL_LINK: cancel}
