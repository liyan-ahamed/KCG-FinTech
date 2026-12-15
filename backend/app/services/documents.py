"""Supporting document storage. Files go to local storage; metadata to financial_documents."""

import hashlib
import os
import re
from pathlib import Path
from uuid import UUID, uuid4

from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import FinancialDocument
from app.services.common import BadRequest

ALLOWED_CONTENT_TYPES = {"application/pdf", "image/png", "image/jpeg", "text/csv",
                         "text/plain"}


def _safe_filename(filename: str) -> str:
    name = os.path.basename(filename or "").strip()
    name = re.sub(r"[^A-Za-z0-9._ -]", "_", name)[:200]
    return name or "document"


def store_document(session: Session, organization_id: UUID, invoice_id: UUID | None,
                   filename: str, content_type: str, content: bytes, *, source: str,
                   uploaded_by: UUID | None) -> FinancialDocument:
    settings = get_settings()
    if not content:
        raise BadRequest("Uploaded file is empty")
    if len(content) > settings.max_upload_bytes:
        raise BadRequest("Uploaded file exceeds the size limit")
    content_type = (content_type or "").split(";")[0].strip().lower()
    if content_type not in ALLOWED_CONTENT_TYPES:
        raise BadRequest("Unsupported document type")
    document_id = uuid4()
    storage_key = f"{organization_id}/{document_id}"
    path = Path(settings.document_storage_dir) / storage_key
    path.parent.mkdir(parents=True, exist_ok=True)
    # Exclusive create: storage keys are never overwritten.
    with open(path, "xb") as handle:
        handle.write(content)
    document = FinancialDocument(id=document_id, organization_id=organization_id,
                                 invoice_id=invoice_id, storage_key=storage_key,
                                 filename=_safe_filename(filename), content_type=content_type,
                                 sha256=hashlib.sha256(content).hexdigest(),
                                 uploaded_by=uploaded_by, source=source, size_bytes=len(content))
    session.add(document)
    session.flush()
    return document


def read_document(document: FinancialDocument) -> bytes:
    path = Path(get_settings().document_storage_dir) / document.storage_key
    return path.read_bytes()
