import base64
import binascii
from datetime import datetime
from uuid import UUID

from fastapi import HTTPException, Query, UploadFile
from sqlalchemy import Select, tuple_
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.services.common import Actor

Limit = Query(default=50, ge=1, le=200)


def staff_actor(ctx) -> Actor:
    return Actor.staff(ctx.user_id, ctx.role)


def portal_actor(ctx) -> Actor:
    return Actor.customer(ctx.customer_id)


def _decode_cursor(cursor: str) -> tuple[datetime, UUID]:
    try:
        raw = base64.urlsafe_b64decode(cursor.encode()).decode()
        created, identifier = raw.split("|", 1)
        return datetime.fromisoformat(created), UUID(identifier)
    except (ValueError, binascii.Error, UnicodeDecodeError):
        raise HTTPException(status_code=400, detail="Invalid cursor")


def paginate(session: Session, statement: Select, model, cursor: str | None,
             limit: int) -> tuple[list, str | None]:
    """Keyset pagination, newest first: {items, next_cursor}."""
    if cursor:
        created, identifier = _decode_cursor(cursor)
        statement = statement.where(tuple_(model.created_at, model.id) < (created, identifier))
    rows = list(session.scalars(statement.order_by(model.created_at.desc(), model.id.desc())
                                .limit(limit + 1)))
    next_cursor = None
    if len(rows) > limit:
        rows = rows[:limit]
        last = rows[-1]
        next_cursor = base64.urlsafe_b64encode(
            f"{last.created_at.isoformat()}|{last.id}".encode()).decode()
    return rows, next_cursor


def upload_limit() -> int:
    from app.models.business import MAX_DOCUMENT_BYTES
    return min(get_settings().max_upload_bytes, MAX_DOCUMENT_BYTES)


def read_upload(file: UploadFile) -> bytes:
    """Synchronous bounded read; upload routes run in the threadpool alongside sync DB work."""
    limit = upload_limit()
    content = file.file.read(limit + 1)
    if len(content) > limit:
        raise HTTPException(status_code=413,
                            detail=f"Uploaded file exceeds the maximum size of {limit} bytes")
    return content
