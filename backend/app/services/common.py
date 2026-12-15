"""Shared helpers for Phase 4 services: domain errors, audit records and business dates."""

from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import LargeBinary, inspect
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import AuditLog


class DomainError(Exception):
    status_code = 400

    def __init__(self, detail: str):
        super().__init__(detail)
        self.detail = detail


class BadRequest(DomainError):
    status_code = 400


class NotFound(DomainError):
    status_code = 404


class Conflict(DomainError):
    status_code = 409


class Forbidden(DomainError):
    status_code = 403


class ServiceUnavailable(DomainError):
    status_code = 503


def now() -> datetime:
    return datetime.now(UTC)


def business_today() -> date:
    """Calendar date in the business timezone (IST by default) for due-date rules."""
    return datetime.now(ZoneInfo(get_settings().business_timezone)).date()


def _jsonable(value: Any) -> Any:
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, datetime | date):
        return value.isoformat()
    if isinstance(value, Decimal):
        return str(value)
    return value


def snapshot(entity: Any, fields: tuple[str, ...] | None = None) -> dict:
    mapper = inspect(entity).mapper
    # Binary columns (document bytes) never go into audit snapshots.
    names = fields or tuple(attr.key for attr in mapper.column_attrs
                            if not any(isinstance(col.type, LargeBinary) for col in attr.columns)
                            and not attr.deferred)
    return {name: _jsonable(getattr(entity, name)) for name in names}


class Actor:
    """Who performed an action. Customers act through a portal token and have no user id."""

    def __init__(self, kind: str, user_id: UUID | None = None, customer_id: UUID | None = None,
                 role: str | None = None):
        self.kind = kind
        self.user_id = user_id
        self.customer_id = customer_id
        self.role = role

    @classmethod
    def staff(cls, user_id: UUID, role: str) -> "Actor":
        return cls("staff", user_id=user_id, role=role)

    @classmethod
    def customer(cls, customer_id: UUID) -> "Actor":
        return cls("customer", customer_id=customer_id)

    @classmethod
    def system(cls) -> "Actor":
        return cls("system")

    def describe(self) -> dict:
        return {"type": self.kind, "user_id": _jsonable(self.user_id),
                "customer_id": _jsonable(self.customer_id), "role": self.role}


def audit(session: Session, organization_id: UUID, actor: Actor, action: str, entity: Any,
          before: dict | None) -> AuditLog:
    """Append an audit entry. `after` is a fresh snapshot plus the acting party."""
    after = snapshot(entity)
    after["_actor"] = actor.describe()
    entry = AuditLog(organization_id=organization_id, actor_id=actor.user_id, action=action,
                     entity_type=entity.__tablename__, entity_id=entity.id, before=before,
                     after=after)
    session.add(entry)
    return entry
