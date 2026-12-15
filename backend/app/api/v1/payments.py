"""Staff payment APIs. Membership is checked in PostgreSQL for every request."""

from datetime import UTC, datetime, timedelta
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.dependencies import OrgContext, org_member
from app.api.v1.common import balance_out, payment_errors, payment_out
from app.core.config import get_settings
from app.core.portal_tokens import generate_portal_token, hash_portal_token
from app.db.session import get_db, get_session_factory
from app.integrations.razorpay.client import get_razorpay_client
from app.models import (
    Invoice,
    OutboxEvent,
    Payment,
    PaymentAllocation,
    PortalToken,
    RazorpayPaymentLink,
    WebhookEvent,
)
from app.schemas.payments import (
    BalanceOut,
    PaymentLinkOut,
    PaymentLinkRequest,
    PaymentLinkResult,
    PaymentOut,
    PortalTokenIssued,
    PortalTokenRequest,
    ReceiptOut,
    SyncResult,
    WebhookEventOut,
)
from app.services import outbox as outbox_service
from app.services.audit import audit
from app.services.payment_links import cancel_link, create_or_reuse_link
from app.services.payment_processing import build_handlers
from app.services.receipts import ReceiptError, ensure_receipt, get_receipt
from app.services.webhooks import InvalidPayload, queue_link_sync

router = APIRouter(prefix="/organizations/{org_id}", tags=["payments"])
Db = Annotated[Session, Depends(get_db)]
Member = Annotated[OrgContext, Depends(org_member())]
Finance = Annotated[OrgContext, Depends(org_member("owner", "admin", "accountant"))]
Admin = Annotated[OrgContext, Depends(org_member("owner", "admin"))]


def _invoice(db: Session, ctx: OrgContext, invoice_id: UUID) -> Invoice:
    invoice = db.scalar(select(Invoice).where(Invoice.organization_id == ctx.organization_id,
                                              Invoice.id == invoice_id))
    if invoice is None:
        raise HTTPException(status_code=404, detail="Invoice not found")
    return invoice


def _link(db: Session, ctx: OrgContext, link_id: UUID) -> RazorpayPaymentLink:
    link = db.scalar(select(RazorpayPaymentLink)
                     .where(RazorpayPaymentLink.organization_id == ctx.organization_id,
                            RazorpayPaymentLink.id == link_id))
    if link is None:
        raise HTTPException(status_code=404, detail="Payment link not found")
    return link


def _payment(db: Session, ctx: OrgContext, payment_id: UUID) -> Payment:
    payment = db.scalar(select(Payment).where(Payment.organization_id == ctx.organization_id,
                                              Payment.id == payment_id))
    if payment is None:
        raise HTTPException(status_code=404, detail="Payment not found")
    return payment


@router.post("/invoices/{invoice_id}/payment-link", response_model=PaymentLinkResult)
def create_payment_link(invoice_id: UUID, ctx: Member, db: Db,
                        body: PaymentLinkRequest | None = None) -> PaymentLinkResult:
    """Create, or return the matching active, link for the verified outstanding balance."""
    body = body or PaymentLinkRequest()
    with payment_errors():
        link, created = create_or_reuse_link(db, ctx.organization_id, invoice_id,
                                             accept_partial=body.accept_partial,
                                             actor_id=ctx.user_id,
                                             client_factory=get_razorpay_client)
        db.commit()
    return PaymentLinkResult(link=PaymentLinkOut.model_validate(link), created=created)


@router.get("/invoices/{invoice_id}/payment-links", response_model=list[PaymentLinkOut])
def list_payment_links(invoice_id: UUID, ctx: Member, db: Db) -> list[RazorpayPaymentLink]:
    _invoice(db, ctx, invoice_id)
    return list(db.scalars(select(RazorpayPaymentLink)
                           .where(RazorpayPaymentLink.organization_id == ctx.organization_id,
                                  RazorpayPaymentLink.invoice_id == invoice_id)
                           .order_by(RazorpayPaymentLink.created_at.desc())))


@router.get("/payment-links/{link_id}", response_model=PaymentLinkOut)
def get_payment_link(link_id: UUID, ctx: Member, db: Db) -> RazorpayPaymentLink:
    return _link(db, ctx, link_id)


@router.post("/payment-links/{link_id}/cancel", response_model=PaymentLinkOut)
def cancel_payment_link(link_id: UUID, ctx: Member, db: Db) -> RazorpayPaymentLink:
    with payment_errors():
        link = cancel_link(db, ctx.organization_id, link_id, ctx.user_id)
        db.commit()
    return link


@router.post("/payment-links/{link_id}/sync", response_model=SyncResult)
def sync_payment_link(link_id: UUID, ctx: Finance, db: Db,
                      process_inline: bool = Query(default=False)) -> SyncResult:
    """Fallback when webhooks cannot be delivered: pull link state from the Razorpay API."""
    with payment_errors():
        try:
            result = queue_link_sync(db, ctx.organization_id, link_id, get_razorpay_client)
        except InvalidPayload as exc:
            raise HTTPException(status_code=502, detail=str(exc))
        audit(db, ctx.organization_id, "payment_link.sync_requested", "razorpay_payment_link",
              link_id, actor_id=ctx.user_id, after={"duplicate": result.duplicate})
        db.commit()
    processing = "queued" if not result.duplicate else "already_recorded"
    if process_inline and not result.duplicate and result.webhook_event_id:
        outbox_id = db.scalar(select(OutboxEvent.id).where(
            OutboxEvent.aggregate_id == result.webhook_event_id,
            OutboxEvent.topic == outbox_service.TOPIC_RAZORPAY_WEBHOOK))
        processing = outbox_service.process_event(get_session_factory(), outbox_id,
                                                  build_handlers(get_razorpay_client))
    return SyncResult(webhook_event_id=result.webhook_event_id, duplicate=result.duplicate,
                      processing=processing)


@router.get("/invoices/{invoice_id}/balance", response_model=BalanceOut)
def get_invoice_balance(invoice_id: UUID, ctx: Member, db: Db) -> BalanceOut:
    return balance_out(db, ctx.organization_id, invoice_id)


@router.get("/invoices/{invoice_id}/payments", response_model=list[PaymentOut])
def invoice_transactions(invoice_id: UUID, ctx: Member, db: Db) -> list[PaymentOut]:
    """Transaction history: payments allocated to the invoice or made through its links."""
    _invoice(db, ctx, invoice_id)
    allocated = select(PaymentAllocation.payment_id).where(
        PaymentAllocation.organization_id == ctx.organization_id,
        PaymentAllocation.invoice_id == invoice_id)
    via_link = select(RazorpayPaymentLink.id).where(
        RazorpayPaymentLink.organization_id == ctx.organization_id,
        RazorpayPaymentLink.invoice_id == invoice_id)
    payments = db.scalars(select(Payment).where(Payment.organization_id == ctx.organization_id,
                                                (Payment.id.in_(allocated))
                                                | (Payment.payment_link_id.in_(via_link)))
                          .order_by(Payment.created_at.desc())).all()
    return [payment_out(db, p) for p in payments]


@router.get("/payments", response_model=dict)
def list_payments(ctx: Member, db: Db, requires_review: bool | None = None,
                  status: str | None = None, before: datetime | None = None,
                  limit: int = Query(default=50, ge=1, le=200)) -> dict:
    query = select(Payment).where(Payment.organization_id == ctx.organization_id)
    if requires_review is not None:
        query = query.where(Payment.requires_review.is_(requires_review))
    if status:
        query = query.where(Payment.status == status)
    if before:
        query = query.where(Payment.created_at < before)
    rows = db.scalars(query.order_by(Payment.created_at.desc()).limit(limit + 1)).all()
    items = [payment_out(db, p).model_dump(mode="json") for p in rows[:limit]]
    next_cursor = rows[limit - 1].created_at.isoformat() if len(rows) > limit else None
    return {"items": items, "next_cursor": next_cursor}


@router.get("/payments/{payment_id}", response_model=PaymentOut)
def get_payment(payment_id: UUID, ctx: Member, db: Db) -> PaymentOut:
    return payment_out(db, _payment(db, ctx, payment_id))


@router.get("/payments/{payment_id}/receipt", response_model=ReceiptOut)
def get_payment_receipt(payment_id: UUID, ctx: Member, db: Db):
    _payment(db, ctx, payment_id)
    receipt = get_receipt(db, ctx.organization_id, payment_id)
    if receipt is None:
        raise HTTPException(status_code=404, detail="Receipt not generated")
    return receipt


@router.post("/payments/{payment_id}/receipt", response_model=ReceiptOut)
def generate_payment_receipt(payment_id: UUID, ctx: Finance, db: Db):
    """Idempotent: returns the existing receipt when one was already generated."""
    payment = _payment(db, ctx, payment_id)
    try:
        receipt = ensure_receipt(db, payment)
    except ReceiptError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    db.commit()
    return receipt


@router.get("/webhook-events", response_model=list[WebhookEventOut])
def list_webhook_events(ctx: Admin, db: Db, status: str | None = None,
                        limit: int = Query(default=50, ge=1, le=200)) -> list[WebhookEvent]:
    query = select(WebhookEvent).where(WebhookEvent.organization_id == ctx.organization_id)
    if status:
        query = query.where(WebhookEvent.status == status)
    return list(db.scalars(query.order_by(WebhookEvent.created_at.desc()).limit(limit)))


@router.post("/webhook-events/{event_id}/replay", response_model=WebhookEventOut)
def replay_webhook_event(event_id: UUID, ctx: Admin, db: Db) -> WebhookEvent:
    """Audited replay of a failed/needs-review event that was routed to this organization."""
    event = db.scalar(select(WebhookEvent).where(WebhookEvent.id == event_id,
                                                 WebhookEvent.organization_id
                                                 == ctx.organization_id))
    if event is None:
        raise HTTPException(status_code=404, detail="Webhook event not found")
    try:
        outbox_service.replay_webhook_event(db, event.id)
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    audit(db, ctx.organization_id, "webhook_event.replayed", "webhook_event", event.id,
          actor_id=ctx.user_id, after={"provider_event_id": event.provider_event_id})
    db.commit()
    db.refresh(event)
    return event


@router.post("/customers/{customer_id}/portal-tokens", response_model=PortalTokenIssued,
             status_code=201)
def issue_portal_token(customer_id: UUID, body: PortalTokenRequest, ctx: Member,
                       db: Db) -> PortalTokenIssued:
    """Issue an invoice-scoped portal token. The raw token is returned once only."""
    invoice = _invoice(db, ctx, body.invoice_id)
    if invoice.customer_id != customer_id or invoice.status == "draft":
        raise HTTPException(status_code=404, detail="Invoice not found for customer")
    now = datetime.now(UTC)
    expires_at = body.expires_at if body.expires_at.tzinfo else body.expires_at.replace(tzinfo=UTC)
    if not now < expires_at <= now + timedelta(days=get_settings().portal_token_max_days):
        raise HTTPException(status_code=422, detail="expires_at must be in the allowed window")
    raw = generate_portal_token()
    token = PortalToken(organization_id=ctx.organization_id, customer_id=customer_id,
                        invoice_id=invoice.id, token_hash=hash_portal_token(raw),
                        expires_at=expires_at)
    db.add(token)
    db.flush()
    audit(db, ctx.organization_id, "portal_token.issued", "portal_token", token.id,
          actor_id=ctx.user_id, after={"invoice_id": str(invoice.id),
                                       "expires_at": expires_at.isoformat()})
    db.commit()
    return PortalTokenIssued(id=token.id, token=raw, invoice_id=invoice.id, expires_at=expires_at)
