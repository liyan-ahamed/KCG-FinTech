"""Invoice and instalment payment links. Amounts always come from verified balances.

Concurrency: every writer locks the invoice row first, then its links. A partial unique
index guarantees at most one active (created/partially_paid) link per invoice.

An invoice governed by an active payment agreement (Phase 4) is collected only through
instalment links; an instalment link asks for min(instalment remaining, outstanding balance).
"""

import logging
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.integrations.razorpay.client import (
    RazorpayClient,
    RazorpayRequestError,
    get_razorpay_client,
)
from app.models import Customer, InstalmentSchedule, Invoice, RazorpayPaymentLink
from app.models.business import ACTIVE_LINK_STATUSES
from app.services.allocations import outstanding_paise
from app.services.audit import audit
from app.services.outbox import TOPIC_RAZORPAY_CANCEL_LINK, RetryLater, enqueue

logger = logging.getLogger(__name__)

RAZORPAY_MIN_PAISE = 100
REUSE_MIN_REMAINING = timedelta(minutes=30)


class PaymentLinkError(Exception):
    status_code = 409


class PaymentLinkNotFound(PaymentLinkError):
    status_code = 404


ClientFactory = Callable[[], RazorpayClient]


def lock_invoice(session: Session, organization_id: UUID, invoice_id: UUID) -> Invoice:
    invoice = session.scalar(select(Invoice).where(Invoice.organization_id == organization_id,
                                                   Invoice.id == invoice_id)
                             .with_for_update().execution_options(populate_existing=True))
    if invoice is None:
        raise PaymentLinkNotFound("Invoice not found")
    return invoice


def active_link(session: Session, organization_id: UUID, invoice_id: UUID,
                lock: bool = False) -> RazorpayPaymentLink | None:
    query = select(RazorpayPaymentLink).where(
        RazorpayPaymentLink.organization_id == organization_id,
        RazorpayPaymentLink.invoice_id == invoice_id,
        RazorpayPaymentLink.status.in_(ACTIVE_LINK_STATUSES))
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    return session.scalar(query)


def remaining_on_link(link: RazorpayPaymentLink) -> int:
    return max(link.amount_paise - link.amount_paid_paise, 0)


def expected_link_amount(session: Session, link: RazorpayPaymentLink, balance: int) -> int:
    """What the link should still collect now: the outstanding balance, or for an instalment
    link the unpaid part of an open instalment of the active agreement (capped by balance)."""
    if link.purpose != "instalment":
        return balance
    from app.services.instalments import OPEN_INSTALMENT_STATUSES, active_agreement
    instalment = session.get(InstalmentSchedule, link.instalment_id) if link.instalment_id else None
    agreement = active_agreement(session, link.organization_id, link.invoice_id)
    if (instalment is None or agreement is None or instalment.agreement_id != agreement.id
            or instalment.status not in OPEN_INSTALMENT_STATUSES):
        return 0
    return min(instalment.amount_paise - instalment.paid_paise, balance)


def _link_reusable(link: RazorpayPaymentLink, amount: int, accept_partial: bool,
                   purpose: str, instalment_id: UUID | None) -> bool:
    if link.purpose != purpose or link.instalment_id != instalment_id:
        return False
    if remaining_on_link(link) != amount or link.accept_partial != accept_partial:
        return False
    return link.expire_by is None or link.expire_by > datetime.now(UTC) + REUSE_MIN_REMAINING


def request_cancellation(session: Session, link: RazorpayPaymentLink, reason: str,
                         actor_id: UUID | None = None) -> None:
    """Retire a link locally now (frees the active slot) and cancel at Razorpay via outbox."""
    if link.status not in ACTIVE_LINK_STATUSES:
        return
    before = {"status": link.status}
    link.status = "cancel_pending"
    link.status_reason = reason[:200]
    session.flush()
    enqueue(session, TOPIC_RAZORPAY_CANCEL_LINK, link.id,
            {"payment_link_id": str(link.id), "organization_id": str(link.organization_id)})
    audit(session, link.organization_id, "payment_link.cancel_requested", "razorpay_payment_link",
          link.id, actor_id=actor_id, before=before,
          after={"status": link.status, "reason": link.status_reason})


def invalidate_stale_links(session: Session, organization_id: UUID, invoice_id: UUID,
                           reason: str = "Outstanding balance changed") -> int:
    """Cancel active links whose payable amount no longer equals what is due on them.

    Call with the invoice row locked. Covers external payments, refunds, void invoices and
    approved adjustments, preventing customers from paying an outdated amount.
    """
    invoice = session.get(Invoice, invoice_id)
    link = active_link(session, organization_id, invoice_id, lock=True)
    if link is None or invoice is None:
        return 0
    balance = outstanding_paise(session, organization_id, invoice_id)
    expected = expected_link_amount(session, link, balance)
    if invoice.status != "issued" or expected <= 0 or remaining_on_link(link) != expected:
        request_cancellation(session, link, reason)
        return 1
    return 0


def cancel_active_links(session: Session, organization_id: UUID, invoice_id: UUID,
                        actor=None, instalment_only: bool = False) -> None:
    """Retire collectable links when agreement terms change (Phase 4). Invoice must be locked."""
    link = active_link(session, organization_id, invoice_id, lock=True)
    if link is None or (instalment_only and link.purpose != "instalment"):
        return
    request_cancellation(session, link, "Payment terms changed by agreement",
                         actor_id=getattr(actor, "user_id", None))


def _reference_id(invoice: Invoice, sequence: int) -> str:
    # Deterministic per invoice and attempt sequence: a retried request after a crash between
    # the Razorpay call and the database commit reuses the same reference and adopts the link.
    return f"cb-{invoice.id.hex[:20]}-{sequence}"


def _link_payload(invoice: Invoice, customer: Customer | None, amount: int, accept_partial: bool,
                  reference_id: str, link_row_hint: str,
                  instalment: InstalmentSchedule | None = None) -> dict:
    settings = get_settings()
    expire_by = datetime.now(UTC) + timedelta(hours=settings.payment_link_expiry_hours)
    payload = {
        "amount": amount,
        "currency": "INR",
        "accept_partial": accept_partial,
        "reference_id": reference_id,
        "description": (f"Invoice {invoice.number}" if instalment is None else
                        f"Invoice {invoice.number} instalment {instalment.sequence}")[:2048],
        "expire_by": int(expire_by.timestamp()),
        "notify": {"sms": False, "email": False},
        "reminder_enable": False,
        "notes": {"organization_id": str(invoice.organization_id),
                  "invoice_id": str(invoice.id), "cashbridge_link_ref": link_row_hint},
    }
    if instalment is not None:
        payload["notes"]["instalment_id"] = str(instalment.id)
    if accept_partial and amount >= 2 * RAZORPAY_MIN_PAISE:
        payload["first_min_partial_amount"] = RAZORPAY_MIN_PAISE
    if customer is not None:
        details = {"name": customer.name[:100]}
        if customer.email:
            details["email"] = customer.email
        if customer.phone:
            details["contact"] = customer.phone
        payload["customer"] = details
    if settings.payment_link_callback_url:
        payload["callback_url"] = settings.payment_link_callback_url
        payload["callback_method"] = "get"
    return payload


def _ts(value) -> datetime | None:
    if not value:
        return None
    return datetime.fromtimestamp(int(value), UTC)


def create_or_reuse_link(session: Session, organization_id: UUID, invoice_id: UUID, *,
                         accept_partial: bool = True, actor_id: UUID | None = None,
                         instalment_id: UUID | None = None,
                         client_factory: ClientFactory = get_razorpay_client
                         ) -> tuple[RazorpayPaymentLink, bool]:
    """Return (link, created). Retry-safe: repeated calls reuse the matching active link.

    The caller commits. The Razorpay call happens while the invoice row is locked so
    concurrent requests cannot create two live links for the same balance.
    """
    invoice = lock_invoice(session, organization_id, invoice_id)
    if invoice.kind != "receivable":
        raise PaymentLinkError("Payment links are only available for receivable invoices")
    if invoice.status != "issued":
        raise PaymentLinkError("Payment links are only available for issued invoices")
    balance = outstanding_paise(session, organization_id, invoice_id)
    if balance <= 0:
        raise PaymentLinkError("Invoice has no outstanding balance")
    from app.services.instalments import OPEN_INSTALMENT_STATUSES, active_agreement
    agreement = active_agreement(session, organization_id, invoice_id)
    instalment = None
    if instalment_id is None:
        if agreement is not None:
            raise PaymentLinkError("Invoice is governed by an active payment agreement; "
                                   "collect through instalment payment links")
        amount, purpose = balance, "invoice"
    else:
        instalment = session.scalar(select(InstalmentSchedule).where(
            InstalmentSchedule.organization_id == organization_id,
            InstalmentSchedule.id == instalment_id,
            InstalmentSchedule.invoice_id == invoice_id).with_for_update())
        if instalment is None:
            raise PaymentLinkNotFound("Instalment not found")
        if agreement is None or instalment.agreement_id != agreement.id:
            raise PaymentLinkError("Instalment does not belong to the active agreement")
        if instalment.status not in OPEN_INSTALMENT_STATUSES:
            raise PaymentLinkError("Instalment is not payable")
        amount = min(instalment.amount_paise - instalment.paid_paise, balance)
        purpose = "instalment"
    if amount < RAZORPAY_MIN_PAISE:
        raise PaymentLinkError("Amount due is below the Razorpay minimum of 100 paise")
    existing = active_link(session, organization_id, invoice_id, lock=True)
    if existing is not None:
        if _link_reusable(existing, amount, accept_partial, purpose, instalment_id):
            return existing, False
        request_cancellation(session, existing, "Replaced: balance or terms changed",
                             actor_id=actor_id)
    customer = session.scalar(select(Customer).where(Customer.organization_id == organization_id,
                                                     Customer.id == invoice.customer_id))
    sequence = session.scalar(select(func.count()).select_from(RazorpayPaymentLink)
                              .where(RazorpayPaymentLink.invoice_id == invoice_id)) + 1
    with client_factory() as client:
        for _ in range(3):
            reference_id = _reference_id(invoice, sequence)
            payload = _link_payload(invoice, customer, amount, accept_partial, reference_id,
                                    reference_id, instalment)
            try:
                data = client.create_payment_link(payload)
            except RazorpayRequestError as exc:
                if "reference" not in exc.description.lower():
                    raise
                data = client.find_payment_link_by_reference(reference_id)
                if data is None:
                    raise
            if (int(data.get("amount", 0)) == amount and data.get("status") == "created"
                    and bool(data.get("accept_partial")) == accept_partial):
                break
            # A link from an interrupted earlier attempt no longer matches: track and retire it.
            orphan = _store_link(session, invoice, data, accept_partial, reference_id,
                                 purpose, instalment_id)
            request_cancellation(session, orphan, "Orphaned link from interrupted attempt",
                                 actor_id=actor_id)
            sequence += 1
        else:
            raise PaymentLinkError("Could not obtain a matching payment link")
    link = _store_link(session, invoice, data, accept_partial, reference_id, purpose,
                       instalment_id)
    audit(session, organization_id, "payment_link.created", "razorpay_payment_link", link.id,
          actor_id=actor_id, after={"provider_link_id": link.provider_link_id,
                                    "amount_paise": link.amount_paise,
                                    "accept_partial": accept_partial, "status": link.status,
                                    "purpose": purpose,
                                    "instalment_id": str(instalment_id) if instalment_id else None})
    return link, True


def _store_link(session: Session, invoice: Invoice, data: dict, accept_partial: bool,
                reference_id: str, purpose: str = "invoice",
                instalment_id: UUID | None = None) -> RazorpayPaymentLink:
    link = session.scalar(select(RazorpayPaymentLink)
                          .where(RazorpayPaymentLink.provider_link_id == data["id"]))
    if link is not None:
        if link.organization_id != invoice.organization_id or link.invoice_id != invoice.id:
            raise PaymentLinkError("Provider link belongs to another invoice")
        return link
    link = RazorpayPaymentLink(organization_id=invoice.organization_id, invoice_id=invoice.id,
                               provider_link_id=data["id"],
                               url=data.get("short_url") or data.get("url") or "",
                               status=_initial_status(data.get("status")),
                               amount_paise=int(data.get("amount", 0)),
                               amount_paid_paise=int(data.get("amount_paid", 0) or 0),
                               accept_partial=accept_partial, reference_id=reference_id,
                               purpose=purpose, instalment_id=instalment_id,
                               provider_order_id=data.get("order_id") or None,
                               expire_by=_ts(data.get("expire_by")))
    session.add(link)
    session.flush()
    return link


def _initial_status(status: str | None) -> str:
    return status if status in ("created", "partially_paid", "paid", "cancelled",
                                "expired") else "created"


def next_link_status(current: str, provider_status: str | None) -> str:
    """Monotonic link state: out-of-order events can never move a link backwards."""
    if not provider_status or provider_status == current:
        return current
    if provider_status == "paid":
        return "paid"
    if current == "paid":
        return current
    if provider_status in ("cancelled", "expired"):
        return provider_status if current in ("created", "partially_paid",
                                              "cancel_pending") else current
    if provider_status == "partially_paid":
        return provider_status if current == "created" else current
    return current


def apply_provider_link_state(session: Session, link: RazorpayPaymentLink, entity: dict,
                              source: str) -> None:
    """Apply provider link status/amount_paid monotonically. Caller holds the link lock."""
    before = {"status": link.status, "amount_paid_paise": link.amount_paid_paise}
    paid = entity.get("amount_paid")
    if paid is not None:
        link.amount_paid_paise = max(link.amount_paid_paise, int(paid))
    new_status = next_link_status(link.status, entity.get("status"))
    if new_status != link.status:
        link.status = new_status
        if new_status == "cancelled":
            link.cancelled_at = link.cancelled_at or datetime.now(UTC)
    if entity.get("order_id") and not link.provider_order_id:
        link.provider_order_id = entity["order_id"]
    after = {"status": link.status, "amount_paid_paise": link.amount_paid_paise}
    if after != before:
        session.flush()
        audit(session, link.organization_id, "payment_link.state_changed",
              "razorpay_payment_link", link.id, before=before, after={**after, "source": source})


def cancel_link(session: Session, organization_id: UUID, link_id: UUID,
                actor_id: UUID | None) -> RazorpayPaymentLink:
    link = session.scalar(select(RazorpayPaymentLink)
                          .where(RazorpayPaymentLink.organization_id == organization_id,
                                 RazorpayPaymentLink.id == link_id))
    if link is None:
        raise PaymentLinkNotFound("Payment link not found")
    lock_invoice(session, organization_id, link.invoice_id)
    session.refresh(link, with_for_update=True)
    if link.status not in ACTIVE_LINK_STATUSES:
        raise PaymentLinkError(f"Payment link is already {link.status}")
    request_cancellation(session, link, "Cancelled by staff", actor_id=actor_id)
    return link


def process_cancel_request(session: Session, link_id: UUID,
                           client_factory: ClientFactory = get_razorpay_client) -> None:
    """Outbox handler: cancel at Razorpay, then record the provider's actual state."""
    link = session.get(RazorpayPaymentLink, link_id)
    if link is None or link.status != "cancel_pending":
        return
    with client_factory() as client:
        try:
            data = client.cancel_payment_link(link.provider_link_id)
        except RazorpayRequestError:
            # Already paid, cancelled or expired at Razorpay: adopt the authoritative state.
            data = client.fetch_payment_link(link.provider_link_id)
    lock_invoice(session, link.organization_id, link.invoice_id)
    session.refresh(link, with_for_update=True)
    apply_provider_link_state(session, link, data, source="cancel")
    if link.status == "cancel_pending":
        # Razorpay still reports the link as live; retry the cancellation with backoff.
        raise RetryLater("Razorpay has not cancelled the payment link yet")
