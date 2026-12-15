"""Secure customer portal endpoints. Every route is scoped to the token's customer and, when
the token is invoice-scoped, to that single invoice. Unauthorized resources return 404."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, UploadFile
from sqlalchemy import select

from app.api.dependencies import DB, PortalContext, portal_customer
from app.api.v1.common import Limit, paginate, portal_actor, read_upload
from app.api.v1.negotiation_common import agreement_detail, terms_from
from app.api.v1.notifications import preference_list
from app.models import (
    Dispute,
    InstalmentSchedule,
    Invoice,
    Notification,
    PaymentAgreement,
)
from app.schemas.resolution import (
    AgreementDetail,
    AgreementResponse,
    DisputeDetail,
    DisputeMessageCreate,
    DisputeMessageResponse,
    DisputeResponse,
    DocumentRequestCreate,
    DocumentRequestResponse,
    DocumentUploadResponse,
    NotificationResponse,
    Page,
    PaymentLinkResponse,
    PortalInvoiceResponse,
    PreferenceList,
    PreferenceUpdate,
    ProposalCreate,
    ReasonBody,
    ResolutionHistory,
    ResolutionRequestCreate,
)
from app.services import disputes as dispute_service
from app.services import negotiation as negotiation_service
from app.services import payment_links
from app.services.allocations import outstanding_paise
from app.services.common import NotFound, now
from app.services.instalments import active_agreement
from app.services.notifications import set_preference
from app.services.portal import PORTAL_VISIBLE_INVOICE_STATUSES, portal_invoice

router = APIRouter(prefix="/portal", tags=["customer-portal"])
Portal = Annotated[PortalContext, Depends(portal_customer)]


def _invoice(db, ctx: PortalContext, invoice_id: UUID, **kwargs) -> Invoice:
    return portal_invoice(db, ctx.organization_id, ctx.customer_id, ctx.invoice_id, invoice_id,
                          **kwargs)


def _invoice_view(db, invoice: Invoice) -> dict:
    agreement = active_agreement(db, invoice.organization_id, invoice.id)
    return {"id": invoice.id, "created_at": invoice.created_at, "number": invoice.number,
            "due_date": invoice.due_date, "status": invoice.status,
            "total_paise": invoice.total_paise,
            "outstanding_paise": max(outstanding_paise(db, invoice.organization_id, invoice.id),
                                     0),
            "active_agreement_id": agreement.id if agreement else None}


def _dispute(db, ctx: PortalContext, dispute_id: UUID, for_update: bool = False) -> Dispute:
    return dispute_service.get_dispute(db, ctx.organization_id, dispute_id,
                                       customer_id=ctx.customer_id,
                                       scope_invoice_id=ctx.invoice_id, for_update=for_update)


def _agreement_scope(ctx: PortalContext) -> dict:
    return {"customer_id": ctx.customer_id, "scope_invoice_id": ctx.invoice_id}


# Invoices ------------------------------------------------------------------------------------

@router.get("/invoices", response_model=Page[PortalInvoiceResponse])
def list_invoices(ctx: Portal, db: DB, cursor: str | None = None, limit: int = Limit):
    statement = select(Invoice).where(Invoice.organization_id == ctx.organization_id,
                                      Invoice.customer_id == ctx.customer_id,
                                      Invoice.status.in_(PORTAL_VISIBLE_INVOICE_STATUSES))
    if ctx.invoice_id:
        statement = statement.where(Invoice.id == ctx.invoice_id)
    items, next_cursor = paginate(db, statement, Invoice, cursor, limit)
    return {"items": [_invoice_view(db, item) for item in items], "next_cursor": next_cursor}


@router.get("/invoices/{invoice_id}", response_model=PortalInvoiceResponse)
def get_invoice(invoice_id: UUID, ctx: Portal, db: DB):
    return _invoice_view(db, _invoice(db, ctx, invoice_id))


@router.get("/invoices/{invoice_id}/resolution-history", response_model=ResolutionHistory)
def resolution_history(invoice_id: UUID, ctx: Portal, db: DB):
    invoice = _invoice(db, ctx, invoice_id)
    disputes = db.scalars(select(Dispute).where(Dispute.organization_id == ctx.organization_id,
                                                Dispute.invoice_id == invoice.id)
                          .order_by(Dispute.created_at)).all()
    agreements = db.scalars(select(PaymentAgreement).where(
        PaymentAgreement.organization_id == ctx.organization_id,
        PaymentAgreement.invoice_id == invoice.id).order_by(PaymentAgreement.created_at)).all()
    instalments = db.scalars(select(InstalmentSchedule).where(
        InstalmentSchedule.organization_id == ctx.organization_id,
        InstalmentSchedule.invoice_id == invoice.id)
        .order_by(InstalmentSchedule.created_at, InstalmentSchedule.sequence)).all()
    return {"invoice": _invoice_view(db, invoice),
            "disputes": [dispute_service.detail(db, d) for d in disputes],
            "agreements": agreements, "instalments": instalments}


# Resolution requests -------------------------------------------------------------------------

@router.post("/invoices/{invoice_id}/disputes", response_model=DisputeResponse, status_code=201)
def raise_dispute(invoice_id: UUID, body: ResolutionRequestCreate, ctx: Portal, db: DB):
    """Disputes, incorrect amounts, incomplete delivery, quality issues, missing PO/delivery
    documents, internal approval delays and expected payment dates (see `category`)."""
    invoice = _invoice(db, ctx, invoice_id, for_update=True, writable=True)
    dispute = dispute_service.create_dispute(
        db, invoice, portal_actor(ctx), category=body.category, reason=body.reason,
        disputed_amount_paise=body.disputed_amount_paise,
        expected_payment_date=body.expected_payment_date)
    db.commit()
    return dispute


@router.get("/disputes", response_model=Page[DisputeResponse])
def list_disputes(ctx: Portal, db: DB, cursor: str | None = None, limit: int = Limit):
    statement = select(Dispute).where(Dispute.organization_id == ctx.organization_id,
                                      Dispute.customer_id == ctx.customer_id)
    if ctx.invoice_id:
        statement = statement.where(Dispute.invoice_id == ctx.invoice_id)
    items, next_cursor = paginate(db, statement, Dispute, cursor, limit)
    return {"items": items, "next_cursor": next_cursor}


@router.get("/disputes/{dispute_id}", response_model=DisputeDetail)
def get_dispute(dispute_id: UUID, ctx: Portal, db: DB):
    return dispute_service.detail(db, _dispute(db, ctx, dispute_id))


@router.post("/disputes/{dispute_id}/messages", response_model=DisputeMessageResponse,
             status_code=201)
def post_message(dispute_id: UUID, body: DisputeMessageCreate, ctx: Portal, db: DB):
    dispute = _dispute(db, ctx, dispute_id, for_update=True)
    message = dispute_service.add_message(db, dispute, portal_actor(ctx), body.body)
    db.commit()
    return message


@router.post("/disputes/{dispute_id}/document-requests", response_model=DocumentRequestResponse,
             status_code=201)
def request_documents(dispute_id: UUID, body: DocumentRequestCreate, ctx: Portal, db: DB):
    """Ask the business for missing purchase orders or delivery documents."""
    dispute = _dispute(db, ctx, dispute_id, for_update=True)
    request = dispute_service.create_document_request(db, dispute, portal_actor(ctx),
                                                      body.description, body.due_date)
    db.commit()
    return request


@router.post("/disputes/{dispute_id}/documents", response_model=DocumentUploadResponse,
             status_code=201)
def upload_document(dispute_id: UUID, ctx: Portal, db: DB, file: Annotated[UploadFile, File()],
                    note: Annotated[str | None, Form(max_length=2000)] = None,
                    document_request_id: Annotated[UUID | None, Form()] = None):
    content = read_upload(file)
    dispute = _dispute(db, ctx, dispute_id, for_update=True)
    document, message = dispute_service.upload_document(
        db, dispute, portal_actor(ctx), filename=file.filename or "document",
        content_type=file.content_type or "", content=content, note=note,
        document_request_id=document_request_id)
    db.commit()
    return {"document": document, "message": message}


# Negotiation ---------------------------------------------------------------------------------

@router.post("/invoices/{invoice_id}/agreements", response_model=AgreementResponse,
             status_code=201)
def propose(invoice_id: UUID, body: ProposalCreate, ctx: Portal, db: DB):
    """Extension request, instalment proposal or payment commitment (`kind`). Requires business
    approval; invoice due dates and balances are never changed by the customer."""
    _invoice(db, ctx, invoice_id, writable=True)
    agreement = negotiation_service.propose(db, ctx.organization_id, invoice_id,
                                            portal_actor(ctx), terms_from(body))
    db.commit()
    return agreement


@router.get("/agreements", response_model=Page[AgreementResponse])
def list_agreements(ctx: Portal, db: DB, cursor: str | None = None, limit: int = Limit):
    statement = select(PaymentAgreement).join(
        Invoice, (Invoice.organization_id == PaymentAgreement.organization_id)
        & (Invoice.id == PaymentAgreement.invoice_id)).where(
        PaymentAgreement.organization_id == ctx.organization_id,
        Invoice.customer_id == ctx.customer_id)
    if ctx.invoice_id:
        statement = statement.where(PaymentAgreement.invoice_id == ctx.invoice_id)
    items, next_cursor = paginate(db, statement, PaymentAgreement, cursor, limit)
    return {"items": items, "next_cursor": next_cursor}


@router.get("/agreements/{agreement_id}", response_model=AgreementDetail)
def get_agreement(agreement_id: UUID, ctx: Portal, db: DB):
    agreement = negotiation_service.get_agreement(db, ctx.organization_id, agreement_id,
                                                  **_agreement_scope(ctx))
    return agreement_detail(db, agreement)


@router.post("/agreements/{agreement_id}/accept", response_model=AgreementResponse)
def accept(agreement_id: UUID, ctx: Portal, db: DB):
    agreement = negotiation_service.customer_accept(db, ctx.organization_id, agreement_id,
                                                    portal_actor(ctx), **_agreement_scope(ctx))
    db.commit()
    return agreement


@router.post("/agreements/{agreement_id}/reject", response_model=AgreementResponse)
def reject(agreement_id: UUID, body: ReasonBody, ctx: Portal, db: DB):
    agreement = negotiation_service.reject(db, ctx.organization_id, agreement_id,
                                           portal_actor(ctx), body.reason, **_agreement_scope(ctx))
    db.commit()
    return agreement


@router.post("/agreements/{agreement_id}/counter", response_model=AgreementResponse,
             status_code=201)
def counter(agreement_id: UUID, body: ProposalCreate, ctx: Portal, db: DB):
    agreement = negotiation_service.counter(db, ctx.organization_id, agreement_id,
                                            portal_actor(ctx), terms_from(body),
                                            **_agreement_scope(ctx))
    db.commit()
    return agreement


@router.post("/agreements/{agreement_id}/cancel", response_model=AgreementResponse)
def withdraw(agreement_id: UUID, body: ReasonBody, ctx: Portal, db: DB):
    """Withdraw the customer's own open proposal."""
    agreement = negotiation_service.cancel(db, ctx.organization_id, agreement_id,
                                           portal_actor(ctx), body.reason, **_agreement_scope(ctx))
    db.commit()
    return agreement


@router.post("/invoices/{invoice_id}/payment-link", response_model=PaymentLinkResponse)
def invoice_payment_link(invoice_id: UUID, ctx: Portal, db: DB):
    _invoice(db, ctx, invoice_id, writable=True)
    link = payment_links.create_payment_link(db, ctx.organization_id, invoice_id,
                                             portal_actor(ctx))
    db.commit()
    return link


@router.post("/instalments/{instalment_id}/payment-link", response_model=PaymentLinkResponse)
def instalment_payment_link(instalment_id: UUID, ctx: Portal, db: DB):
    instalment = db.scalar(select(InstalmentSchedule).where(
        InstalmentSchedule.organization_id == ctx.organization_id,
        InstalmentSchedule.id == instalment_id))
    if instalment is None:
        raise NotFound("Instalment not found")
    _invoice(db, ctx, instalment.invoice_id, writable=True)
    link = payment_links.create_payment_link(db, ctx.organization_id, instalment.invoice_id,
                                             portal_actor(ctx), instalment_id=instalment.id)
    db.commit()
    return link


# Notifications -------------------------------------------------------------------------------

def _customer_notifications(ctx: PortalContext):
    return select(Notification).where(Notification.organization_id == ctx.organization_id,
                                      Notification.recipient_type == "customer",
                                      Notification.customer_id == ctx.customer_id)


@router.get("/notifications", response_model=Page[NotificationResponse])
def list_notifications(ctx: Portal, db: DB, unread: bool = False, cursor: str | None = None,
                       limit: int = Limit):
    statement = _customer_notifications(ctx)
    if unread:
        statement = statement.where(Notification.read_at.is_(None))
    items, next_cursor = paginate(db, statement, Notification, cursor, limit)
    return {"items": items, "next_cursor": next_cursor}


@router.post("/notifications/{notification_id}/read", response_model=NotificationResponse)
def mark_read(notification_id: UUID, ctx: Portal, db: DB):
    notification = db.scalar(_customer_notifications(ctx).where(
        Notification.id == notification_id))
    if notification is None:
        raise NotFound("Notification not found")
    notification.read_at = notification.read_at or now()
    db.commit()
    return notification


@router.get("/notification-preferences", response_model=PreferenceList)
def get_preferences(ctx: Portal, db: DB):
    return preference_list(db, ctx.organization_id, customer_id=ctx.customer_id)


@router.put("/notification-preferences", response_model=PreferenceList)
def update_preferences(body: PreferenceUpdate, ctx: Portal, db: DB):
    for item in body.preferences:
        set_preference(db, ctx.organization_id, item.category, item.in_app, item.email,
                       customer_id=ctx.customer_id)
    db.commit()
    return preference_list(db, ctx.organization_id, customer_id=ctx.customer_id)
