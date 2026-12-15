"""Payment links for invoices and instalments without duplicate collection.

Rules: at most one collectable link per invoice (database partial unique index); an invoice
governed by an active agreement is collected only through instalment links; link amounts never
exceed the invoice's outstanding balance; partial payments are disabled on the provider.
"""

from datetime import timedelta
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.integrations.razorpay import client as razorpay
from app.models import Customer, InstalmentSchedule, Invoice, RazorpayPaymentLink
from app.services.allocations import outstanding_paise
from app.services.common import (
    Actor,
    Conflict,
    NotFound,
    ServiceUnavailable,
    audit,
    now,
    snapshot,
)
from app.services.instalments import OPEN_INSTALMENT_STATUSES, active_agreement

ACTIVE_LINK_STATUSES = ("created", "partially_paid")


def active_links(session: Session, organization_id: UUID,
                 invoice_id: UUID) -> list[RazorpayPaymentLink]:
    return list(session.scalars(select(RazorpayPaymentLink).where(
        RazorpayPaymentLink.organization_id == organization_id,
        RazorpayPaymentLink.invoice_id == invoice_id,
        RazorpayPaymentLink.status.in_(ACTIVE_LINK_STATUSES)).with_for_update()))


def cancel_link(session: Session, link: RazorpayPaymentLink, actor: Actor) -> RazorpayPaymentLink:
    if link.status not in ACTIVE_LINK_STATUSES:
        raise Conflict("Payment link is not active")
    before = snapshot(link)
    try:
        razorpay.get_client().cancel_payment_link(link.provider_link_id)
    except razorpay.RazorpayUnavailable as exc:
        raise ServiceUnavailable("Could not cancel the payment link with the provider; "
                                 "retry later") from exc
    link.status = "cancelled"
    link.cancelled_at = now()
    session.flush()
    audit(session, link.organization_id, actor, "payment_link.cancelled", link, before)
    return link


def cancel_active_links(session: Session, organization_id: UUID, invoice_id: UUID,
                        actor: Actor, instalment_only: bool = False) -> None:
    for link in active_links(session, organization_id, invoice_id):
        if instalment_only and link.purpose != "instalment":
            continue
        cancel_link(session, link, actor)


def create_payment_link(session: Session, organization_id: UUID, invoice_id: UUID,
                        actor: Actor, instalment_id: UUID | None = None) -> RazorpayPaymentLink:
    invoice = session.scalar(select(Invoice).where(Invoice.organization_id == organization_id,
                                                   Invoice.id == invoice_id).with_for_update())
    if invoice is None:
        raise NotFound("Invoice not found")
    if invoice.status != "issued":
        raise Conflict("Payment links can only be created for issued invoices")
    outstanding = outstanding_paise(session, organization_id, invoice_id)
    if outstanding <= 0:
        raise Conflict("Invoice has no outstanding balance")
    agreement = active_agreement(session, organization_id, invoice_id)
    instalment = None
    if instalment_id is None:
        if agreement is not None:
            raise Conflict("Invoice is governed by an active payment agreement; "
                           "collect through instalment payment links")
        amount, purpose = outstanding, "invoice"
    else:
        instalment = session.scalar(select(InstalmentSchedule).where(
            InstalmentSchedule.organization_id == organization_id,
            InstalmentSchedule.id == instalment_id,
            InstalmentSchedule.invoice_id == invoice_id))
        if instalment is None:
            raise NotFound("Instalment not found")
        if agreement is None or instalment.agreement_id != agreement.id:
            raise Conflict("Instalment does not belong to the active agreement")
        if instalment.status not in OPEN_INSTALMENT_STATUSES:
            raise Conflict("Instalment is not payable")
        amount = min(instalment.amount_paise - instalment.paid_paise, outstanding)
        purpose = "instalment"
    existing = active_links(session, organization_id, invoice_id)
    for link in existing:
        if (link.purpose == purpose and link.instalment_id == instalment_id
                and link.amount_paise == amount):
            return link  # idempotent: reuse the identical collectable link
    if existing:
        raise Conflict("Another payment link is active for this invoice; cancel it first")
    try:
        client = razorpay.get_client()
    except razorpay.RazorpayUnavailable as exc:
        raise ServiceUnavailable(str(exc)) from exc
    customer = session.scalar(select(Customer).where(Customer.organization_id == organization_id,
                                                     Customer.id == invoice.customer_id))
    link_id = uuid4()
    expires_at = now() + timedelta(days=get_settings().payment_link_expiry_days)
    description = (f"Invoice {invoice.number}" if instalment is None else
                   f"Invoice {invoice.number} instalment {instalment.sequence}")
    notes = {"organization_id": str(organization_id), "invoice_id": str(invoice_id),
             "link_id": str(link_id)}
    if instalment is not None:
        notes["instalment_id"] = str(instalment.id)
    try:
        provider = client.create_payment_link(
            amount_paise=amount, reference_id=str(link_id), description=description,
            customer={"name": customer.name, "email": customer.email, "contact": customer.phone},
            expire_by=int(expires_at.timestamp()), notes=notes)
    except razorpay.RazorpayUnavailable as exc:
        raise ServiceUnavailable(str(exc)) from exc
    link = RazorpayPaymentLink(id=link_id, organization_id=organization_id, invoice_id=invoice_id,
                               provider_link_id=provider.id, url=provider.url,
                               status=provider.status, purpose=purpose,
                               instalment_id=instalment_id, amount_paise=amount,
                               expires_at=expires_at)
    try:
        with session.begin_nested():
            session.add(link)
            session.flush()
    except IntegrityError as exc:
        try:
            client.cancel_payment_link(provider.id)
        except razorpay.RazorpayUnavailable:
            pass
        raise Conflict("Another payment link is active for this invoice") from exc
    audit(session, organization_id, actor, "payment_link.created", link, None)
    return link
