"""Staff negotiation, instalment tracking and instalment payment link endpoints.

Invoice payment links and portal tokens are served by the Phase 3 and Phase 2 routers."""

from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select

from app.api.dependencies import (
    APPROVER_ROLES,
    DB,
    MANAGER_ROLES,
    MEMBER_ROLES,
    StaffContext,
    org_member,
)
from app.api.v1.common import payment_errors
from app.api.v1.negotiation_common import agreement_detail, terms_from
from app.api.v1.resolution_common import Limit, paginate, staff_actor
from app.integrations.razorpay.client import get_razorpay_client
from app.models import InstalmentSchedule, PaymentAgreement
from app.schemas.payments import PaymentLinkOut, PaymentLinkRequest, PaymentLinkResult
from app.schemas.resolution import (
    AgreementKind,
    AgreementStatus,
    InstalmentResponse,
    InstalmentStatus,
    Page,
    ProposalCreate,
    ReasonBody,
    StaffAgreementDetail,
    StaffAgreementResponse,
)
from app.services import negotiation as service
from app.services.common import NotFound
from app.services.payment_links import create_or_reuse_link

router = APIRouter(prefix="/organizations/{org_id}", tags=["negotiation"])
Member = Annotated[StaffContext, Depends(org_member(*MEMBER_ROLES))]
Manager = Annotated[StaffContext, Depends(org_member(*MANAGER_ROLES))]
Approver = Annotated[StaffContext, Depends(org_member(*APPROVER_ROLES))]


@router.get("/agreements", response_model=Page[StaffAgreementResponse])
def list_agreements(ctx: Member, db: DB, status: Annotated[list[AgreementStatus] | None, Query()] = None,
                    kind: Annotated[list[AgreementKind] | None, Query()] = None,
                    invoice_id: UUID | None = None, cursor: str | None = None,
                    limit: int = Limit):
    statement = select(PaymentAgreement).where(
        PaymentAgreement.organization_id == ctx.organization_id)
    if status:
        statement = statement.where(PaymentAgreement.status.in_(status))
    if kind:
        statement = statement.where(PaymentAgreement.kind.in_(kind))
    if invoice_id:
        statement = statement.where(PaymentAgreement.invoice_id == invoice_id)
    items, next_cursor = paginate(db, statement, PaymentAgreement, cursor, limit)
    return {"items": items, "next_cursor": next_cursor}


@router.get("/agreements/{agreement_id}", response_model=StaffAgreementDetail)
def get_agreement(agreement_id: UUID, ctx: Member, db: DB):
    return agreement_detail(db, service.get_agreement(db, ctx.organization_id, agreement_id))


@router.post("/invoices/{invoice_id}/agreements", response_model=StaffAgreementResponse,
             status_code=201)
def propose(invoice_id: UUID, body: ProposalCreate, ctx: Member, db: DB):
    """Business proposal, early payment discount offer, or replacement of an active agreement.
    Proposals by an owner/admin carry business approval; others await approval."""
    agreement = service.propose(db, ctx.organization_id, invoice_id, staff_actor(ctx),
                                terms_from(body))
    db.commit()
    return agreement


@router.post("/agreements/{agreement_id}/counter", response_model=StaffAgreementResponse,
             status_code=201)
def counter(agreement_id: UUID, body: ProposalCreate, ctx: Member, db: DB):
    agreement = service.counter(db, ctx.organization_id, agreement_id, staff_actor(ctx),
                                terms_from(body))
    db.commit()
    return agreement


@router.post("/agreements/{agreement_id}/approve", response_model=StaffAgreementResponse)
def approve(agreement_id: UUID, ctx: Approver, db: DB):
    agreement = service.business_approve(db, ctx.organization_id, agreement_id, staff_actor(ctx))
    db.commit()
    return agreement


@router.post("/agreements/{agreement_id}/accept", response_model=StaffAgreementResponse)
def accept(agreement_id: UUID, ctx: Approver, db: DB):
    """v1 contract alias of /approve (business acceptance by owner/admin)."""
    return approve(agreement_id, ctx, db)


@router.post("/agreements/{agreement_id}/reject", response_model=StaffAgreementResponse)
def reject(agreement_id: UUID, body: ReasonBody, ctx: Approver, db: DB):
    agreement = service.reject(db, ctx.organization_id, agreement_id, staff_actor(ctx),
                               body.reason)
    db.commit()
    return agreement


@router.post("/agreements/{agreement_id}/cancel", response_model=StaffAgreementResponse)
def cancel(agreement_id: UUID, body: ReasonBody, ctx: Member, db: DB):
    agreement = service.cancel(db, ctx.organization_id, agreement_id, staff_actor(ctx),
                               body.reason)
    db.commit()
    return agreement


@router.get("/instalments", response_model=Page[InstalmentResponse])
def list_instalments(ctx: Member, db: DB, status: Annotated[list[InstalmentStatus] | None, Query()] = None,
                     due_from: date | None = None, due_to: date | None = None,
                     invoice_id: UUID | None = None, agreement_id: UUID | None = None,
                     cursor: str | None = None, limit: int = Limit):
    statement = select(InstalmentSchedule).where(
        InstalmentSchedule.organization_id == ctx.organization_id)
    if status:
        statement = statement.where(InstalmentSchedule.status.in_(status))
    if due_from:
        statement = statement.where(InstalmentSchedule.due_date >= due_from)
    if due_to:
        statement = statement.where(InstalmentSchedule.due_date <= due_to)
    if invoice_id:
        statement = statement.where(InstalmentSchedule.invoice_id == invoice_id)
    if agreement_id:
        statement = statement.where(InstalmentSchedule.agreement_id == agreement_id)
    items, next_cursor = paginate(db, statement, InstalmentSchedule, cursor, limit)
    return {"items": items, "next_cursor": next_cursor}


@router.post("/instalments/{instalment_id}/payment-link", response_model=PaymentLinkResult)
def instalment_payment_link(instalment_id: UUID, ctx: Member, db: DB,
                            body: PaymentLinkRequest | None = None) -> PaymentLinkResult:
    """Create, or reuse, the Razorpay link for an open instalment of the active agreement.

    Amount is min(instalment remaining, invoice outstanding). Uses the Phase 3 payment link
    service, so webhooks, outbox cancellation and receipts apply unchanged."""
    instalment = db.scalar(select(InstalmentSchedule).where(
        InstalmentSchedule.organization_id == ctx.organization_id,
        InstalmentSchedule.id == instalment_id))
    if instalment is None:
        raise NotFound("Instalment not found")
    body = body or PaymentLinkRequest()
    with payment_errors():
        link, created = create_or_reuse_link(db, ctx.organization_id, instalment.invoice_id,
                                             accept_partial=body.accept_partial,
                                             actor_id=ctx.user_id, instalment_id=instalment.id,
                                             client_factory=get_razorpay_client)
        db.commit()
    return PaymentLinkResult(link=PaymentLinkOut.model_validate(link), created=created)
