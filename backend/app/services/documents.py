"""Supporting document storage. Bytes go to the durable shared storage backend
(app.integrations.storage; PostgreSQL `document_blobs` by default); metadata and links
(invoice, payment, dispute) to financial_documents.

Two validation levels:
- `strict=True` (staff/portal document routes and dispute evidence): the format is detected
  from the bytes, images are fully decoded with Pillow and PDFs need a header and an EOF
  marker (app.services.file_validation). PNG, JPEG, WebP and PDF only, up to 5 MB.
- default (Phase 5 statement imports, extraction uploads, payment receipts): declared type
  from the caller's allow-list, checked against leading bytes.
"""

import hashlib
import os
import re
from dataclasses import dataclass
from uuid import UUID, uuid4

from sqlalchemy import Select, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.integrations.storage import StorageError, get_storage, read_bytes
from app.models import Dispute, FinancialDocument, Invoice, Payment
from app.models.business import DOCUMENT_TYPES
from app.services.common import BadRequest, Conflict, NotFound
from app.services.file_validation import validate_document

ALLOWED_CONTENT_TYPES = {"application/pdf", "image/png", "image/jpeg", "text/csv",
                         "text/plain"}
# Leading bytes for binary types; a declared type must agree with the content.
_SIGNATURES = {"application/pdf": (b"%PDF-",), "image/png": (b"\x89PNG\r\n\x1a\n",),
               "image/jpeg": (b"\xff\xd8\xff",)}
# Document types that must be linked to an invoice when uploaded through the document routes.
_INVOICE_REQUIRED = ("invoice", "purchase_order", "delivery_receipt", "credit_note")


def _safe_filename(filename: str) -> str:
    name = os.path.basename(filename or "").strip()
    name = re.sub(r"[^A-Za-z0-9._ -]", "_", name)[:200]
    return name or "document"


def validate_upload(content: bytes, content_type: str, allowed: set[str] | None = None,
                    max_bytes: int | None = None) -> str:
    """Return the normalized content type or raise BadRequest."""
    if not content:
        raise BadRequest("Uploaded file is empty")
    if len(content) > (max_bytes or get_settings().max_upload_bytes):
        raise BadRequest("Uploaded file exceeds the size limit")
    content_type = (content_type or "").split(";")[0].strip().lower()
    if content_type not in (allowed or ALLOWED_CONTENT_TYPES):
        raise BadRequest("Unsupported document type")
    signatures = _SIGNATURES.get(content_type)
    if signatures and not content.startswith(signatures):
        raise BadRequest("File content does not match its declared type")
    if content_type in ("text/csv", "text/plain") and b"\x00" in content[:4096]:
        raise BadRequest("File content does not match its declared type")
    return content_type


@dataclass(frozen=True)
class DocumentLinks:
    invoice_id: UUID | None = None
    payment_id: UUID | None = None
    dispute_id: UUID | None = None


def resolve_links(session: Session, organization_id: UUID, links: DocumentLinks) -> DocumentLinks:
    """Verify every linked record belongs to the organization (404 otherwise). A dispute link
    implies its invoice."""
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
    return DocumentLinks(invoice_id=invoice_id, payment_id=links.payment_id,
                         dispute_id=links.dispute_id)


def require_links(document_type: str, links: DocumentLinks) -> None:
    """Association rules for the general document routes (not for Phase 5 extraction uploads,
    which create the invoice from the document)."""
    if document_type in _INVOICE_REQUIRED and links.invoice_id is None:
        raise BadRequest(f"A {document_type.replace('_', ' ')} must be linked to an invoice")
    if document_type == "payment_receipt" and links.invoice_id is None \
            and links.payment_id is None:
        raise BadRequest("A payment receipt must be linked to a payment or an invoice")
    if document_type == "dispute_evidence" and links.dispute_id is None:
        raise BadRequest("Dispute evidence must be uploaded to a dispute")


def store_document(session: Session, organization_id: UUID, invoice_id: UUID | None,
                   filename: str | None, content_type: str | None, content: bytes, *,
                   source: str, uploaded_by: UUID | None, document_type: str | None = None,
                   allowed: set[str] | None = None, max_bytes: int | None = None,
                   payment_id: UUID | None = None, dispute_id: UUID | None = None,
                   strict: bool = False) -> FinancialDocument:
    """Validate, store the bytes and record the metadata. The caller commits."""
    document_type = document_type or "other"
    if document_type not in DOCUMENT_TYPES:
        raise BadRequest("Unsupported document_type")
    links = resolve_links(session, organization_id,
                          DocumentLinks(invoice_id=invoice_id, payment_id=payment_id,
                                        dispute_id=dispute_id))
    if strict:
        checked = validate_document(filename, content_type, content,
                                    **({"max_bytes": max_bytes} if max_bytes else {}))
        content_type, safe_name = checked.content_type, checked.filename
    else:
        content_type = validate_upload(content, content_type or "", allowed, max_bytes)
        safe_name = _safe_filename(filename or "")
    document_id = uuid4()
    storage_key = get_storage().put(session, organization_id, f"{organization_id}/{document_id}",
                                    content)
    document = FinancialDocument(id=document_id, organization_id=organization_id,
                                 invoice_id=links.invoice_id, payment_id=links.payment_id,
                                 dispute_id=links.dispute_id, storage_key=storage_key,
                                 filename=safe_name, content_type=content_type,
                                 sha256=hashlib.sha256(content).hexdigest(),
                                 uploaded_by=uploaded_by, source=source, size_bytes=len(content),
                                 document_type=document_type)
    session.add(document)
    session.flush()
    return document


def read_document(session: Session, document: FinancialDocument) -> bytes:
    return read_bytes(session, document.storage_key)


def metadata_query(organization_id: UUID) -> Select:
    return select(FinancialDocument).where(FinancialDocument.organization_id == organization_id)


def get_metadata(session: Session, organization_id: UUID, document_id: UUID,
                 statement: Select | None = None) -> FinancialDocument:
    """One document visible through `statement` (default: the organization's documents)."""
    query = statement if statement is not None else metadata_query(organization_id)
    document = session.scalar(query.where(FinancialDocument.id == document_id))
    if document is None:
        raise NotFound("Document not found")
    return document


def load_content(session: Session, organization_id: UUID, document_id: UUID,
                 statement: Select | None = None) -> tuple[FinancialDocument, bytes]:
    """Metadata and bytes of one visible document, with its SHA-256 checksum verified."""
    document = get_metadata(session, organization_id, document_id, statement)
    try:
        content = read_document(session, document)
    except (StorageError, OSError) as exc:
        raise Conflict("Document content is not available in storage") from exc
    if hashlib.sha256(content).hexdigest() != document.sha256:
        raise Conflict("Document content failed its integrity check")
    return document, content
