"""Invoice amounts, derived balances and statuses.

All money is integer INR paise. Per line: gross = quantity * unit_price; taxable = gross -
discount; tax = taxable * tax_rate_bps / 10000 rounded half up to the paise; line total =
taxable + tax. Invoice totals are sums of line values, so they always reconcile with items.
Paid amounts, outstanding balances, payment status and dispute status are derived from
allocations, approved adjustments and disputes; they are never stored or client-writable.
"""

from datetime import UTC, date, datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import (
    Dispute,
    FinancialAdjustment,
    Invoice,
    InvoiceItem,
    Payment,
    PaymentAllocation,
)
from app.services.allocations import outstanding_paise  # noqa: F401 - canonical balance rule


class InvoiceRuleError(ValueError):
    """A business rule rejected the operation (mapped to HTTP 409)."""


def line_amounts(quantity: int, unit_price_paise: int, discount_paise: int,
                 tax_rate_bps: int) -> tuple[int, int]:
    """Return (tax_paise, line_total_paise)."""
    gross = quantity * unit_price_paise
    if discount_paise < 0 or discount_paise > gross:
        raise InvoiceRuleError("Line discount must be between zero and the line amount")
    taxable = gross - discount_paise
    tax = (taxable * tax_rate_bps + 5_000) // 10_000
    return tax, taxable + tax


def apply_line(item: InvoiceItem) -> None:
    item.tax_paise, item.line_total_paise = line_amounts(
        item.quantity, item.unit_price_paise, item.discount_paise or 0, item.tax_rate_bps or 0)


def load_items(session: Session, invoice: Invoice) -> list[InvoiceItem]:
    return list(session.scalars(select(InvoiceItem)
                                .where(InvoiceItem.organization_id == invoice.organization_id,
                                       InvoiceItem.invoice_id == invoice.id)
                                .order_by(InvoiceItem.position, InvoiceItem.created_at)))


def recalculate(session: Session, invoice: Invoice) -> None:
    session.flush()
    items = load_items(session, invoice)
    for item in items:
        apply_line(item)
    invoice.subtotal_paise = sum(i.quantity * i.unit_price_paise for i in items)
    invoice.discount_paise = sum(i.discount_paise for i in items)
    invoice.tax_paise = sum(i.tax_paise for i in items)
    invoice.total_paise = invoice.subtotal_paise - invoice.discount_paise + invoice.tax_paise
    session.flush()


def _allocated_subquery(organization_id_col, invoice_id_col):
    return (select(func.coalesce(func.sum(PaymentAllocation.amount_paise), 0))
            .where(PaymentAllocation.organization_id == organization_id_col,
                   PaymentAllocation.invoice_id == invoice_id_col,
                   PaymentAllocation.status == "active").scalar_subquery())


def _adjusted_subquery(organization_id_col, invoice_id_col):
    return (select(func.coalesce(func.sum(FinancialAdjustment.amount_paise), 0))
            .where(FinancialAdjustment.organization_id == organization_id_col,
                   FinancialAdjustment.invoice_id == invoice_id_col,
                   FinancialAdjustment.status == "approved").scalar_subquery())


paid_expr = _allocated_subquery(Invoice.organization_id, Invoice.id)
adjusted_expr = _adjusted_subquery(Invoice.organization_id, Invoice.id)
outstanding_expr = Invoice.total_paise + adjusted_expr - paid_expr


def balances(session: Session, organization_id: UUID,
             invoice_ids: list[UUID]) -> dict[UUID, tuple[int, int]]:
    """Return {invoice_id: (paid_paise, adjustments_paise)} in one round trip."""
    if not invoice_ids:
        return {}
    rows = session.execute(select(Invoice.id, paid_expr, adjusted_expr)
                           .where(Invoice.organization_id == organization_id,
                                  Invoice.id.in_(invoice_ids)))
    return {row[0]: (int(row[1]), int(row[2])) for row in rows}


def dispute_statuses(session: Session, organization_id: UUID,
                     invoice_ids: list[UUID]) -> dict[UUID, str]:
    """Latest dispute status per invoice; invoices without disputes are absent."""
    if not invoice_ids:
        return {}
    rows = session.execute(select(Dispute.invoice_id, Dispute.status)
                           .where(Dispute.organization_id == organization_id,
                                  Dispute.invoice_id.in_(invoice_ids))
                           .order_by(Dispute.invoice_id, Dispute.created_at.desc())
                           .distinct(Dispute.invoice_id))
    return {row[0]: row[1] for row in rows}


def payment_status(total: int, adjustments: int, paid: int) -> str:
    due = total + adjustments
    if paid <= 0:
        return "paid" if due <= 0 else "unpaid"
    return "paid" if paid >= due else "partially_paid"


def today() -> date:
    return datetime.now(UTC).date()


def derived_fields(invoice: Invoice, paid: int, adjustments: int, dispute: str | None) -> dict:
    outstanding = invoice.total_paise + adjustments - paid
    return {
        "paid_paise": paid,
        "adjustments_paise": adjustments,
        "outstanding_paise": outstanding,
        "payment_status": payment_status(invoice.total_paise, adjustments, paid),
        "dispute_status": dispute or "none",
        "is_overdue": bool(invoice.status == "issued" and invoice.due_date
                           and invoice.due_date < today() and outstanding > 0),
    }


def payment_history(session: Session, organization_id: UUID, invoice_id: UUID) -> list[dict]:
    rows = session.execute(select(PaymentAllocation, Payment)
                           .join(Payment, (Payment.organization_id == PaymentAllocation.organization_id)
                                 & (Payment.id == PaymentAllocation.payment_id))
                           .where(PaymentAllocation.organization_id == organization_id,
                                  PaymentAllocation.invoice_id == invoice_id)
                           .order_by(PaymentAllocation.created_at))
    return [{"allocation_id": a.id, "payment_id": p.id, "amount_paise": a.amount_paise,
             "allocation_status": a.status, "method": p.method, "payment_status": p.status,
             "allocated_at": a.created_at} for a, p in rows]


def has_active_allocations(session: Session, invoice: Invoice) -> bool:
    return bool(session.scalar(select(func.count()).select_from(PaymentAllocation)
                               .where(PaymentAllocation.organization_id == invoice.organization_id,
                                      PaymentAllocation.invoice_id == invoice.id,
                                      PaymentAllocation.status == "active")))
