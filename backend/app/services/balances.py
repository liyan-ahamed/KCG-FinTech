"""Read-only derived balances. Nothing here is stored; PostgreSQL rows are the authority."""

from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import FinancialAdjustment, Invoice, Payment, PaymentAllocation


@dataclass(frozen=True)
class InvoiceBalance:
    invoice_id: UUID
    status: str
    total_paise: int
    approved_adjustments_paise: int
    allocated_paise: int
    outstanding_paise: int
    payment_status: str
    currency: str = "INR"


def payment_status_for(invoice_status: str, payable: int, allocated: int) -> str:
    if invoice_status == "void":
        return "void"
    if invoice_status == "draft":
        return "draft"
    if allocated <= 0:
        return "unpaid" if payable > 0 else "paid"
    return "paid" if allocated >= payable else "partially_paid"


def invoice_balance(session: Session, organization_id: UUID, invoice_id: UUID) -> InvoiceBalance:
    invoice = session.scalar(select(Invoice).where(Invoice.organization_id == organization_id,
                                                   Invoice.id == invoice_id))
    if invoice is None:
        raise LookupError("Invoice not found")
    allocated = int(session.scalar(select(func.coalesce(func.sum(PaymentAllocation.amount_paise), 0))
                               .where(PaymentAllocation.organization_id == organization_id,
                                      PaymentAllocation.invoice_id == invoice_id,
                                      PaymentAllocation.status == "active")))
    adjustments = int(session.scalar(select(func.coalesce(func.sum(FinancialAdjustment.amount_paise), 0))
                                 .where(FinancialAdjustment.organization_id == organization_id,
                                        FinancialAdjustment.invoice_id == invoice_id,
                                        FinancialAdjustment.status == "approved")))
    payable = invoice.total_paise + adjustments
    return InvoiceBalance(invoice_id=invoice.id, status=invoice.status,
                          total_paise=invoice.total_paise, approved_adjustments_paise=adjustments,
                          allocated_paise=allocated, outstanding_paise=max(payable - allocated, 0),
                          payment_status=payment_status_for(invoice.status, payable, allocated))


def allocated_from_payment(session: Session, organization_id: UUID, payment_id: UUID) -> int:
    return int(session.scalar(select(func.coalesce(func.sum(PaymentAllocation.amount_paise), 0))
                          .where(PaymentAllocation.organization_id == organization_id,
                                 PaymentAllocation.payment_id == payment_id,
                                 PaymentAllocation.status == "active")))


def unapplied_paise(session: Session, payment: Payment) -> int:
    """Received but not allocated and not refunded. Requires review when positive."""
    if payment.status not in ("confirmed", "refunded"):
        return 0
    used = allocated_from_payment(session, payment.organization_id, payment.id)
    return max(payment.amount_paise - payment.refunded_paise - used, 0)
