"""Audit trail writer. Snapshots must never contain credentials or token material."""

from datetime import date, datetime
from typing import Any
from uuid import UUID

from sqlalchemy.orm import Session

from app.models import AuditLog

_SECRET_FIELDS = {"password", "password_hash", "token", "token_hash", "refresh_token",
                  "access_token"}


def _json_safe(value: Any) -> Any:
    if isinstance(value, (UUID, datetime, date)):
        return value.isoformat() if not isinstance(value, UUID) else str(value)
    return value


def snapshot(obj: Any, fields: list[str] | tuple[str, ...]) -> dict:
    return {field: _json_safe(getattr(obj, field)) for field in fields
            if field not in _SECRET_FIELDS}


def record(session: Session, *, action: str, entity_type: str, entity_id: UUID,
           organization_id: UUID | None = None, actor_id: UUID | None = None,
           before: dict | None = None, after: dict | None = None) -> AuditLog:
    """Add an audit row to the caller's transaction; it commits with the business change."""
    for payload in (before, after):
        if payload and _SECRET_FIELDS & payload.keys():
            raise ValueError("Audit payload must not contain secrets")
    entry = AuditLog(organization_id=organization_id, actor_id=actor_id, action=action,
                     entity_type=entity_type, entity_id=entity_id, before=before, after=after)
    session.add(entry)
    return entry


def audit(session: Session, organization_id: UUID, action: str, entity_type: str,
          entity_id: UUID, *, actor_id: UUID | None = None, before: dict | None = None,
          after: dict | None = None) -> AuditLog:
    """Positional form used by payment services. actor_id None means the system."""
    return record(session, action=action, entity_type=entity_type, entity_id=entity_id,
                  organization_id=organization_id, actor_id=actor_id, before=before, after=after)
