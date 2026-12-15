from uuid import UUID

from sqlalchemy.orm import Session

from app.models import AuditLog


def audit(session: Session, organization_id: UUID, action: str, entity_type: str,
          entity_id: UUID, *, actor_id: UUID | None = None, before: dict | None = None,
          after: dict | None = None) -> AuditLog:
    """Append an audit record inside the caller's transaction. actor_id None means system."""
    entry = AuditLog(organization_id=organization_id, actor_id=actor_id, action=action,
                     entity_type=entity_type, entity_id=entity_id, before=before, after=after)
    session.add(entry)
    return entry
