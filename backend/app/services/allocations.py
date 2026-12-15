"""Financial writes must use these locked, tenant-scoped operations."""

from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import FinancialAdjustment, Invoice, Payment, PaymentAllocation


class AllocationError(ValueError):
    pass


def outstanding_paise(session: Session, organization_id: UUID, invoice_id: UUID) -> int:
    invoice = session.scalar(select(Invoice).where(Invoice.organization_id == organization_id,
                                                   Invoice.id == invoice_id))
    if invoice is None:
        raise AllocationError("Invoice not found in organization")
    allocated = int(session.scalar(select(func.coalesce(func.sum(PaymentAllocation.amount_paise), 0))
                               .where(PaymentAllocation.organization_id == organization_id,
                                      PaymentAllocation.invoice_id == invoice_id,
                                      PaymentAllocation.status == "active")))
    adjustments = int(session.scalar(select(func.coalesce(func.sum(FinancialAdjustment.amount_paise), 0))
                                 .where(FinancialAdjustment.organization_id == organization_id,
                                        FinancialAdjustment.invoice_id == invoice_id,
                                        FinancialAdjustment.status == "approved")))
    return invoice.total_paise + adjustments - allocated


def allocate_payment(session: Session, organization_id: UUID, payment_id: UUID,
                     invoice_id: UUID, amount_paise: int) -> PaymentAllocation:
    """Call inside a transaction; lock the parent rows in stable order across writers."""
    if amount_paise <= 0:
        raise AllocationError("Allocation amount must be positive")
    # Lock both parents. Every allocation writer must use this path.
    payment = session.scalar(select(Payment).where(Payment.organization_id == organization_id,
                                                   Payment.id == payment_id).with_for_update())
    invoice = session.scalar(select(Invoice).where(Invoice.organization_id == organization_id,
                                                   Invoice.id == invoice_id).with_for_update())
    if payment is None or invoice is None:
        raise AllocationError("Payment or invoice not found in organization")
    if payment.status != "confirmed" or invoice.status != "issued":
        raise AllocationError("Payment must be confirmed and invoice issued")
    if payment.customer_id and payment.customer_id != invoice.customer_id:
        raise AllocationError("Payment and invoice customers differ")
    used = int(session.scalar(select(func.coalesce(func.sum(PaymentAllocation.amount_paise), 0))
                          .where(PaymentAllocation.organization_id == organization_id,
                                 PaymentAllocation.payment_id == payment_id,
                                 PaymentAllocation.status == "active")))
    if amount_paise > payment.amount_paise - payment.refunded_paise - used:
        raise AllocationError("Allocation exceeds available payment")
    if amount_paise > outstanding_paise(session, organization_id, invoice_id):
        raise AllocationError("Allocation exceeds invoice balance")
    allocation = PaymentAllocation(organization_id=organization_id, payment_id=payment_id,
                                   invoice_id=invoice_id, amount_paise=amount_paise)
    session.add(allocation)
    session.flush()
    # Verified payments fulfil instalments of an active agreement (Phase 4).
    from app.services.instalments import sync_invoice
    sync_invoice(session, organization_id, invoice_id)
    return allocation


def approve_adjustment(session: Session, organization_id: UUID, adjustment_id: UUID,
                       approver_id: UUID) -> FinancialAdjustment:
    adjustment = session.scalar(select(FinancialAdjustment)
                                .where(FinancialAdjustment.organization_id == organization_id,
                                       FinancialAdjustment.id == adjustment_id).with_for_update())
    if adjustment is None or adjustment.status != "proposed":
        raise AllocationError("Proposed adjustment not found in organization")
    invoice = session.scalar(select(Invoice).where(Invoice.organization_id == organization_id,
                                                   Invoice.id == adjustment.invoice_id)
                             .with_for_update())
    if invoice is None or invoice.status == "void":
        raise AllocationError("Active invoice not found")
    if outstanding_paise(session, organization_id, invoice.id) + adjustment.amount_paise < 0:
        raise AllocationError("Adjustment would make invoice balance negative")
    adjustment.status = "approved"
    adjustment.approved_by = approver_id
    session.flush()
    from app.services.instalments import sync_invoice
    sync_invoice(session, organization_id, invoice.id)
    # Live payment links for the old balance must not be paid; retire them (invoice is locked).
    from app.services.payment_links import invalidate_stale_links
    invalidate_stale_links(session, organization_id, invoice.id,
                           reason="Balance changed by approved adjustment")
    return adjustment
