"""Financial document storage in PostgreSQL (BYTEA).

Files are validated from their bytes (see file_validation), then stored in
financial_documents.content together with filename, MIME type, size, SHA-256, organization,
uploader and upload time. Nothing is written to the API server's filesystem. Every read is
scoped by organization; binary content is loaded only by the explicit content readers.
"""

import hashlib
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import Select, select
from sqlalchemy.orm import Session, undefer

from app.models import Dispute, FinancialDocument, Invoice, Payment
from app.models.business import DOCUMENT_TYPES
from app.services.common import BadRequest, Conflict, NotFound
from app.services.file_validation import validate_document

CUSTOMER_DOCUMENT_TYPES = ("purchase_order", "delivery_receipt", "payment_proof", "other")
# Which association each document type needs.
_INVOICE_REQUIRED = ("invoice", "purchase_order", "delivery_receipt")


@dataclass(frozen=True)
class DocumentLinks:
    invoice_id: UUID | None = None
    payment_id: UUID | None = None
    dispute_id: UUID | None = None


def _resolve_links(session: Session, organization_id: UUID, document_type: str,
                   links: DocumentLinks) -> DocumentLinks:
    """Verify every linked record belongs to the organization (404 otherwise)."""
    if document_type not in DOCUMENT_TYPES:
        raise BadRequest("Unsupported document_type")
    invoice_id = links.invoice_id
    if links.dispute_id is not None:
        dispute = session.scalar(select(Dispute).where(Dispute.organization_id == organization_id,
                                                       Dispute.id == links.dispute_id))
        if dispute is None:
            raise NotFound("Dispute not found")
        if invoice_id is not None and invoice_id != dispute.invoice_id:
            raise BadRequest("invoice_id does not match the dispute's invoice")
        invoice_id = dispute.invoice_id
    if invoice_id is not None and session.scalar(
            select(Invoice.id).where(Invoice.organization_id == organization_id,
                                     Invoice.id == invoice_id)) is None:
        raise NotFound("Invoice not found")
    if links.payment_id is not None and session.scalar(
            select(Payment.id).where(Payment.organization_id == organization_id,
                                     Payment.id == links.payment_id)) is None:
        raise NotFound("Payment not found")
    if document_type in _INVOICE_REQUIRED and invoice_id is None:
        raise BadRequest(f"A {document_type.replace('_', ' ')} must be linked to an invoice")
    if document_type == "payment_proof" and invoice_id is None and links.payment_id is None:
        raise BadRequest("A payment proof must be linked to a payment or an invoice")
    if document_type == "dispute_evidence" and links.dispute_id is None:
        raise BadRequest("Dispute evidence must be uploaded to a dispute")
    return DocumentLinks(invoice_id=invoice_id, payment_id=links.payment_id,
                         dispute_id=links.dispute_id)


def store_document(session: Session, organization_id: UUID, *, filename: str | None,
                   content_type: str | None, content: bytes, source: str,
                   uploaded_by: UUID | None, document_type: str = "other",
                   links: DocumentLinks = DocumentLinks(),
                   max_bytes: int | None = None) -> FinancialDocument:
    """Validate and store one document in the database. The caller commits."""
    links = _resolve_links(session, organization_id, document_type, links)
    checked = validate_document(filename, content_type, content,
                                **({"max_bytes": max_bytes} if max_bytes else {}))
    document = FinancialDocument(organization_id=organization_id,
                                 invoice_id=links.invoice_id, payment_id=links.payment_id,
                                 dispute_id=links.dispute_id, document_type=document_type,
                                 content=content, filename=checked.filename,
                                 content_type=checked.content_type,
                                 sha256=hashlib.sha256(content).hexdigest(),
                                 size_bytes=checked.size_bytes, uploaded_by=uploaded_by,
                                 source=source)
    session.add(document)
    session.flush()
    return document


def metadata_query(organization_id: UUID) -> Select:
    """Metadata only: `content` is deferred and never loaded by this query."""
    return select(FinancialDocument).where(FinancialDocument.organization_id == organization_id)


def get_metadata(session: Session, organization_id: UUID, document_id: UUID,
                 statement: Select | None = None) -> FinancialDocument:
    query = (statement if statement is not None else metadata_query(organization_id))
    document = session.scalar(query.where(FinancialDocument.id == document_id))
    if document is None:
        raise NotFound("Document not found")
    return document


@dataclass(frozen=True)
class DocumentContent:
    id: UUID
    organization_id: UUID
    filename: str
    content_type: str
    sha256: str
    size_bytes: int
    content: bytes


def load_content(session: Session, organization_id: UUID, document_id: UUID,
                 statement: Select | None = None) -> DocumentContent:
    """Load the bytes of one document visible through `statement`, verifying its checksum."""
    query = (statement if statement is not None else metadata_query(organization_id))
    document = session.scalar(query.where(FinancialDocument.id == document_id)
                              .options(undefer(FinancialDocument.content)))
    if document is None:
        raise NotFound("Document not found")
    if document.content is None:
        raise Conflict("Document content is not stored in the database yet "
                       "(legacy file; run scripts/import_legacy_documents.py)")
    if hashlib.sha256(document.content).hexdigest() != document.sha256:
        raise Conflict("Document content failed its integrity check")
    return DocumentContent(id=document.id, organization_id=document.organization_id,
                           filename=document.filename, content_type=document.content_type,
                           sha256=document.sha256, size_bytes=len(document.content),
                           content=document.content)
