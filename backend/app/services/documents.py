"""Supporting document storage. Bytes go to the durable shared storage backend
(app.integrations.storage); metadata to financial_documents."""

import hashlib
import os
import re
from uuid import UUID, uuid4

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.integrations.storage import get_storage, read_bytes
from app.models import FinancialDocument
from app.services.common import BadRequest

ALLOWED_CONTENT_TYPES = {"application/pdf", "image/png", "image/jpeg", "text/csv",
                         "text/plain"}
# Leading bytes for binary types; a declared type must agree with the content.
_SIGNATURES = {"application/pdf": (b"%PDF-",), "image/png": (b"\x89PNG\r\n\x1a\n",),
               "image/jpeg": (b"\xff\xd8\xff",)}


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


def store_document(session: Session, organization_id: UUID, invoice_id: UUID | None,
                   filename: str, content_type: str, content: bytes, *, source: str,
                   uploaded_by: UUID | None, document_type: str | None = None,
                   allowed: set[str] | None = None,
                   max_bytes: int | None = None) -> FinancialDocument:
    content_type = validate_upload(content, content_type, allowed, max_bytes)
    document_id = uuid4()
    storage_key = get_storage().put(session, organization_id, f"{organization_id}/{document_id}",
                                    content)
    document = FinancialDocument(id=document_id, organization_id=organization_id,
                                 invoice_id=invoice_id, storage_key=storage_key,
                                 filename=_safe_filename(filename), content_type=content_type,
                                 sha256=hashlib.sha256(content).hexdigest(),
                                 uploaded_by=uploaded_by, source=source, size_bytes=len(content),
                                 document_type=document_type)
    session.add(document)
    session.flush()
    return document


def read_document(session: Session, document: FinancialDocument) -> bytes:
    return read_bytes(session, document.storage_key)
