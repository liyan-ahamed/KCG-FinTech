"""Cross-source payment safety shared by reconciliation, external, cash and cheque payments.

- One money movement is booked once: a normalized transaction reference may back only one
  live payment in an organization, whatever the method or source (bank statement, customer
  submission, cheque, Razorpay).
- Allocations always go through the locked `allocate_payment` service, in a stable invoice
  order, and may never exceed the verified payment amount or any invoice balance.
- Reversals keep history: allocations become 'reversed' and the payment 'cancelled'.
"""

from uuid import UUID

from pydantic import BaseModel, Field
from sqlalchemy import func, or_, select
from sqlalchemy.orm import Session

from app.models import Invoice, Payment, PaymentAllocation
from app.services.allocations import allocate_payment, outstanding_paise
from app.services.audit import audit
from app.services.bank_import import normalize_reference
from app.services.common import BadRequest, Conflict, now
from app.services.instalments import sync_invoice
from app.services.payment_links import invalidate_stale_links, lock_invoice
from app.services.transitions import require_transition

LIVE_PAYMENT_STATUSES = ("pending", "confirmed", "refunded")


class AllocationLine(BaseModel):
    invoice_id: UUID
    amount_paise: int = Field(gt=0)


def reference_in_use(session: Session, organization_id: UUID, reference: str | None,
                     exclude_payment_id: UUID | None = None) -> Payment | None:
    """A live payment already carrying this reference (any method, incl. Razorpay ids)."""
    key = normalize_reference(reference)
    if not key:
        return None
    normalized = func.upper(func.regexp_replace(Payment.external_reference, "[^A-Za-z0-9]", "",
                                                "g"))
    provider = func.upper(func.regexp_replace(Payment.provider_payment_id, "[^A-Za-z0-9]", "",
                                              "g"))
    query = select(Payment).where(Payment.organization_id == organization_id,
                                  Payment.status.in_(LIVE_PAYMENT_STATUSES),
                                  or_(normalized == key, provider == key))
    if exclude_payment_id is not None:
        query = query.where(Payment.id != exclude_payment_id)
    return session.scalar(query.limit(1))


def ensure_reference_unused(session: Session, organization_id: UUID, reference: str | None,
                            exclude_payment_id: UUID | None = None) -> None:
    if reference_in_use(session, organization_id, reference, exclude_payment_id) is not None:
        raise Conflict("A payment with this transaction reference is already recorded")


def validate_plan(session: Session, organization_id: UUID, customer_id: UUID | None,
                  lines: list[AllocationLine], amount_paise: int) -> list[AllocationLine]:
    """Static checks before any lock: same organization, customer, open invoices, totals."""
    if not lines:
        return []
    ids = [line.invoice_id for line in lines]
    if len(set(ids)) != len(ids):
        raise BadRequest("Each invoice may appear only once in an allocation")
    if sum(line.amount_paise for line in lines) > amount_paise:
        raise BadRequest("Allocations exceed the payment amount")
    invoices = {i.id: i for i in session.scalars(select(Invoice).where(
        Invoice.organization_id == organization_id, Invoice.id.in_(ids)))}
    for line in lines:
        invoice = invoices.get(line.invoice_id)
        if invoice is None:
            raise BadRequest("Invoice not found in organization")
        if invoice.kind != "receivable" or invoice.status != "issued":
            raise BadRequest(f"Invoice {invoice.number} is not open for payment")
        if customer_id is not None and invoice.customer_id != customer_id:
            raise BadRequest(f"Invoice {invoice.number} belongs to another customer")
        if line.amount_paise > outstanding_paise(session, organization_id, invoice.id):
            raise BadRequest(f"Allocation exceeds the balance of invoice {invoice.number}")
    return sorted(lines, key=lambda line: str(line.invoice_id))


def allocate_lines(session: Session, organization_id: UUID, payment: Payment,
                   lines: list[AllocationLine], actor_id: UUID | None) -> list[PaymentAllocation]:
    """Allocate in stable invoice order; the locked service re-validates every amount."""
    created = []
    for line in sorted(lines, key=lambda line: str(line.invoice_id)):
        allocation = allocate_payment(session, organization_id, payment.id, line.invoice_id,
                                      line.amount_paise)
        audit(session, organization_id, "allocation.created", "payment_allocation",
              allocation.id, actor_id=actor_id,
              after={"payment_id": str(payment.id), "invoice_id": str(line.invoice_id),
                     "amount_paise": line.amount_paise, "method": payment.method})
        invalidate_stale_links(session, organization_id, line.invoice_id,
                               reason="Balance changed by a verified external payment")
        created.append(allocation)
    return created


def allocated_total(session: Session, organization_id: UUID, payment_id: UUID) -> int:
    return int(session.scalar(select(func.coalesce(func.sum(PaymentAllocation.amount_paise), 0))
                              .where(PaymentAllocation.organization_id == organization_id,
                                     PaymentAllocation.payment_id == payment_id,
                                     PaymentAllocation.status == "active")))


def cancel_payment(session: Session, organization_id: UUID, payment: Payment, reason: str,
                   actor_id: UUID | None) -> list[UUID]:
    """Reverse active allocations (history kept) and cancel the payment. Not for Razorpay."""
    if payment.provider == "razorpay":
        raise Conflict("Razorpay payments are corrected through refunds")
    if payment.refunded_paise:
        raise Conflict("Refunded payments cannot be cancelled")
    allocations = session.scalars(select(PaymentAllocation).where(
        PaymentAllocation.organization_id == organization_id,
        PaymentAllocation.payment_id == payment.id,
        PaymentAllocation.status == "active")).all()
    invoice_ids = sorted({a.invoice_id for a in allocations}, key=str)
    for invoice_id in invoice_ids:  # stable lock order across writers
        lock_invoice(session, organization_id, invoice_id)
    session.refresh(payment, with_for_update=True)
    try:
        require_transition("payment", payment.status, "cancelled")
    except ValueError as exc:
        raise Conflict(str(exc))
    before = {"status": payment.status, "bank_transaction_id": str(payment.bank_transaction_id)
              if payment.bank_transaction_id else None}
    for allocation in allocations:
        allocation.status = "reversed"
        audit(session, organization_id, "allocation.reversed", "payment_allocation",
              allocation.id, actor_id=actor_id,
              after={"reason": reason[:300], "amount_paise": allocation.amount_paise})
    payment.status = "cancelled"
    payment.cancelled_at = now()
    payment.cancel_reason = reason[:500]
    payment.bank_transaction_id = None  # frees the bank credit for a corrected match
    session.flush()
    for invoice_id in invoice_ids:
        sync_invoice(session, organization_id, invoice_id)
        invalidate_stale_links(session, organization_id, invoice_id,
                               reason="Balance changed by a payment reversal")
    audit(session, organization_id, "payment.cancelled", "payment", payment.id,
          actor_id=actor_id, before=before, after={"status": "cancelled", "reason": reason[:300]})
    return invoice_ids
