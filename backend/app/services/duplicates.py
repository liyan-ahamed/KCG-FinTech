"""Duplicate invoice warnings for an existing invoice or a draft about to be created."""

from datetime import timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.integrations.duplicates import DetectionResult, InvoiceDocument, detect
from app.models import Customer, Invoice, InvoiceItem, Supplier
from app.services.common import NotFound

LOOKBACK_DAYS = 400
MAX_COMPARE = 300


def _party_name(session: Session, invoice: Invoice) -> str | None:
    model, party_id = ((Customer, invoice.customer_id) if invoice.kind == "receivable"
                       else (Supplier, invoice.supplier_id))
    return session.scalar(select(model.name).where(model.organization_id
                                                   == invoice.organization_id,
                                                   model.id == party_id))


def _text(session: Session, invoice: Invoice) -> str:
    items = session.scalars(select(InvoiceItem.description).where(
        InvoiceItem.organization_id == invoice.organization_id,
        InvoiceItem.invoice_id == invoice.id))
    return " ".join([*items, invoice.notes or ""])


def to_document(session: Session, invoice: Invoice) -> InvoiceDocument:
    return InvoiceDocument(id=invoice.id, number=invoice.number,
                           counterparty_id=invoice.customer_id or invoice.supplier_id,
                           counterparty_name=_party_name(session, invoice),
                           total_paise=invoice.total_paise, issue_date=invoice.issue_date,
                           text=_text(session, invoice))


def check(session: Session, organization_id: UUID, target: InvoiceDocument,
          kind: str) -> DetectionResult:
    """Compare against same-kind, non-void invoices of this organization only."""
    query = select(Invoice).where(Invoice.organization_id == organization_id,
                                  Invoice.kind == kind, Invoice.status != "void")
    if target.issue_date:
        query = query.where((Invoice.issue_date.is_(None))
                            | (Invoice.issue_date >= target.issue_date
                               - timedelta(days=LOOKBACK_DAYS)))
    if target.id:
        query = query.where(Invoice.id != target.id)
    others = session.scalars(query.order_by(Invoice.created_at.desc()).limit(MAX_COMPARE)).all()
    return detect(target, [to_document(session, o) for o in others])


def check_invoice(session: Session, organization_id: UUID, invoice_id: UUID) -> DetectionResult:
    invoice = session.scalar(select(Invoice).where(Invoice.organization_id == organization_id,
                                                   Invoice.id == invoice_id))
    if invoice is None:
        raise NotFound("Invoice not found")
    return check(session, organization_id, to_document(session, invoice), invoice.kind)
