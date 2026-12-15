"""Customer portal tokens: random, hashed at rest, expiring, revocable and scope-limited.

A token is scoped to one customer and optionally to one invoice. Portal holders only ever see
issued receivable invoices inside that scope, never drafts, payables or other customers.
"""

from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.core.portal_tokens import generate_portal_token, hash_portal_token
from app.models import Invoice, PortalToken

DEFAULT_TTL = timedelta(days=14)
VISIBLE_STATUSES = ("issued", "void")
PORTAL_VISIBLE_INVOICE_STATUSES = VISIBLE_STATUSES


class PortalError(ValueError):
    pass


def resolve_expiry(expires_at: datetime | None) -> datetime:
    now = datetime.now(UTC)
    if expires_at is None:
        return now + DEFAULT_TTL
    if expires_at.tzinfo is None:
        raise PortalError("expires_at must include a timezone")
    if expires_at <= now + timedelta(minutes=5):
        raise PortalError("expires_at must be at least five minutes in the future")
    max_days = get_settings().portal_token_max_days
    if expires_at > now + timedelta(days=max_days):
        raise PortalError(f"expires_at may be at most {max_days} days ahead")
    return expires_at


def issue(session: Session, organization_id: UUID, customer_id: UUID, invoice_id: UUID | None,
          expires_at: datetime | None, created_by: UUID) -> tuple[PortalToken, str, str]:
    raw = generate_portal_token()
    token = PortalToken(organization_id=organization_id, customer_id=customer_id,
                        invoice_id=invoice_id, token_hash=hash_portal_token(raw),
                        expires_at=resolve_expiry(expires_at), created_by=created_by)
    session.add(token)
    session.flush()
    # The token travels in the URL fragment, which browsers never send to servers or proxies.
    url = f"{get_settings().frontend_url.rstrip('/')}/portal#token={raw}"
    return token, raw, url


def authenticate(session: Session, raw: str) -> PortalToken:
    if not raw or len(raw) > 200:
        raise PortalError
    token = session.scalar(select(PortalToken).where(PortalToken.token_hash == hash_portal_token(raw)))
    now = datetime.now(UTC)
    if token is None or token.revoked_at is not None or token.expires_at <= now:
        raise PortalError
    token.last_used_at = now
    return token


def visible_invoices(token: PortalToken):
    stmt = select(Invoice).where(Invoice.organization_id == token.organization_id,
                                 Invoice.customer_id == token.customer_id,
                                 Invoice.kind == "receivable",
                                 Invoice.status.in_(VISIBLE_STATUSES))
    if token.invoice_id is not None:
        stmt = stmt.where(Invoice.id == token.invoice_id)
    return stmt


def portal_invoice(session: Session, organization_id: UUID, customer_id: UUID,
                   scope_invoice_id: UUID | None, invoice_id: UUID, *,
                   for_update: bool = False, writable: bool = False) -> Invoice:
    """Return the invoice only if this portal session may see it; otherwise 404 (no leak).

    writable=True additionally requires an issued (not void) invoice, for customer actions.
    """
    from app.services.common import NotFound
    if scope_invoice_id is not None and scope_invoice_id != invoice_id:
        raise NotFound("Invoice not found")
    statement = select(Invoice).where(Invoice.organization_id == organization_id,
                                      Invoice.id == invoice_id,
                                      Invoice.customer_id == customer_id,
                                      Invoice.kind == "receivable",
                                      Invoice.status.in_(VISIBLE_STATUSES))
    if for_update:
        statement = statement.with_for_update()
    invoice = session.scalar(statement)
    if invoice is None or (writable and invoice.status != "issued"):
        raise NotFound("Invoice not found")
    return invoice
