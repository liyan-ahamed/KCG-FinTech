"""Customer portal tokens and invoice-specific authorization."""

import hashlib
import hmac
import secrets
from datetime import datetime, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.security import _key
from app.models import Customer, Invoice, PortalToken
from app.services.common import Actor, BadRequest, NotFound, audit, now

PORTAL_VISIBLE_INVOICE_STATUSES = ("issued", "void")


def hash_portal_token(raw: str) -> str:
    """Keyed hash so a database leak alone cannot be replayed as portal access."""
    return hmac.new(_key().encode(), raw.encode(), hashlib.sha256).hexdigest()


def issue_portal_token(session: Session, organization_id: UUID, customer_id: UUID,
                       expires_at: datetime, invoice_id: UUID | None,
                       actor: Actor) -> tuple[PortalToken, str]:
    customer = session.scalar(select(Customer).where(Customer.organization_id == organization_id,
                                                     Customer.id == customer_id))
    if customer is None:
        raise NotFound("Customer not found")
    if invoice_id is not None:
        invoice = session.scalar(select(Invoice).where(Invoice.organization_id == organization_id,
                                                       Invoice.id == invoice_id,
                                                       Invoice.customer_id == customer_id))
        if invoice is None:
            raise NotFound("Invoice not found for customer")
    current = now()
    if expires_at.tzinfo is None:
        raise BadRequest("expires_at must include a timezone")
    limit = current + timedelta(days=get_settings().portal_token_max_days)
    if not current < expires_at <= limit:
        raise BadRequest("expires_at must be in the future and within the allowed portal window")
    raw = secrets.token_urlsafe(32)
    token = PortalToken(organization_id=organization_id, customer_id=customer_id,
                        token_hash=hash_portal_token(raw), expires_at=expires_at,
                        invoice_id=invoice_id)
    session.add(token)
    session.flush()
    audit(session, organization_id, actor, "portal_token.issued", token, None)
    return token, raw


def authenticate_portal_token(session: Session, raw: str) -> PortalToken | None:
    if not raw or len(raw) > 200:
        return None
    token = session.scalar(select(PortalToken).where(PortalToken.token_hash ==
                                                     hash_portal_token(raw)))
    current = now()
    if token is None or token.revoked_at is not None or token.expires_at <= current:
        return None
    token.last_used_at = current
    session.flush()
    return token


def portal_invoice(session: Session, organization_id: UUID, customer_id: UUID,
                   scope_invoice_id: UUID | None, invoice_id: UUID, *,
                   for_update: bool = False, writable: bool = False) -> Invoice:
    """Return the invoice only if this portal session may see it; otherwise 404 (no leak)."""
    if scope_invoice_id is not None and scope_invoice_id != invoice_id:
        raise NotFound("Invoice not found")
    statement = select(Invoice).where(Invoice.organization_id == organization_id,
                                      Invoice.id == invoice_id,
                                      Invoice.customer_id == customer_id,
                                      Invoice.status.in_(PORTAL_VISIBLE_INVOICE_STATUSES))
    if for_update:
        statement = statement.with_for_update()
    invoice = session.scalar(statement)
    if invoice is None:
        raise NotFound("Invoice not found")
    if writable and invoice.status != "issued":
        raise NotFound("Invoice not found")
    return invoice
