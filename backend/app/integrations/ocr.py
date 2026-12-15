"""Stable interface for document OCR (for example the ML teammate's PaddleOCR integration).

Document bytes live in PostgreSQL. OCR code receives them through these tenant-scoped
functions and never touches the database or the HTTP layer directly. This module performs no
OCR and trains nothing; it only defines the input/output contract and the data access.

In-process use (e.g. a Celery task):

    with new_session() as session:
        for item in pending_documents(session, organization_id, document_types=["invoice"]):
            document = load_for_ocr(session, organization_id, item.id)
            result = engine.extract(document)   # an OcrEngine implementation

A separate ML service can instead call `GET /api/v1/organizations/{org_id}/documents/{id}/content`
with the access token of a read-only `auditor` member, which returns the raw bytes.
"""

from datetime import datetime
from typing import Protocol
from uuid import UUID

from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import FinancialDocument
from app.services.documents import load_content

OCR_CONTENT_TYPES = ("image/png", "image/jpeg", "image/webp", "application/pdf")


class OcrDocumentInfo(BaseModel):
    """Metadata only, for choosing what to process."""
    id: UUID
    organization_id: UUID
    document_type: str
    content_type: str
    filename: str
    size_bytes: int | None
    sha256: str
    invoice_id: UUID | None
    payment_id: UUID | None
    dispute_id: UUID | None
    uploaded_at: datetime


class OcrDocument(BaseModel):
    """One document's bytes plus the metadata an OCR engine needs.

    `content` is PNG, JPEG or WebP image bytes, or PDF bytes (render pages before image OCR).
    """
    id: UUID
    organization_id: UUID
    content_type: str
    filename: str
    sha256: str
    content: bytes = Field(repr=False)


class OcrTextBlock(BaseModel):
    text: str
    confidence: float = Field(ge=0, le=1)
    page: int = Field(default=1, ge=1)
    # Polygon or box in source pixel coordinates, as the engine reports it.
    box: list[list[float]] | None = None


class OcrResult(BaseModel):
    document_id: UUID
    sha256: str  # checksum of the bytes that were read, to tie results to exact content
    engine: str
    blocks: list[OcrTextBlock] = []
    fields: dict[str, str] = {}  # optional extracted values, e.g. invoice_number, total


class OcrEngine(Protocol):
    def extract(self, document: OcrDocument) -> OcrResult: ...


def pending_documents(session: Session, organization_id: UUID, *,
                      document_types: list[str] | None = None,
                      uploaded_after: datetime | None = None,
                      limit: int = 100) -> list[OcrDocumentInfo]:
    """Documents of one organization with bytes in the database, oldest first."""
    statement = select(FinancialDocument).where(
        FinancialDocument.organization_id == organization_id,
        FinancialDocument.content_type.in_(OCR_CONTENT_TYPES),
        FinancialDocument.content.is_not(None))
    if document_types:
        statement = statement.where(FinancialDocument.document_type.in_(document_types))
    if uploaded_after is not None:
        statement = statement.where(FinancialDocument.created_at > uploaded_after)
    rows = session.scalars(statement.order_by(FinancialDocument.created_at,
                                              FinancialDocument.id).limit(min(limit, 500)))
    return [OcrDocumentInfo(id=row.id, organization_id=row.organization_id,
                            document_type=row.document_type, content_type=row.content_type,
                            filename=row.filename, size_bytes=row.size_bytes, sha256=row.sha256,
                            invoice_id=row.invoice_id, payment_id=row.payment_id,
                            dispute_id=row.dispute_id, uploaded_at=row.created_at)
            for row in rows]


def load_for_ocr(session: Session, organization_id: UUID, document_id: UUID) -> OcrDocument:
    """Bytes of one document of this organization; the SHA-256 checksum is verified."""
    loaded = load_content(session, organization_id, document_id)
    return OcrDocument(id=loaded.id, organization_id=loaded.organization_id,
                       content_type=loaded.content_type, filename=loaded.filename,
                       sha256=loaded.sha256, content=loaded.content)
