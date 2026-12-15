"""Staff Payment Resolution Centre endpoints."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Query, UploadFile
from sqlalchemy import select

from app.api.dependencies import (
    APPROVER_ROLES,
    DB,
    MANAGER_ROLES,
    MEMBER_ROLES,
    StaffContext,
    org_member,
)
from app.api.v1.resolution_common import (
    Limit,
    paginate,
    read_upload,
    staff_actor,
    upload_limit,
)
from app.models import AuditLog, Dispute
from app.schemas.business import AuditLogResponse
from app.schemas.resolution import (
    DisputeAssignment,
    DisputeCategory,
    DisputeMessageCreate,
    DisputeResolution,
    DisputeStatus,
    DocumentRequestCreate,
    DocumentRequestResponse,
    DocumentRequestReview,
    DocumentType,
    InformationRequest,
    Page,
    Priority,
    StaffDisputeDetail,
    StaffDisputeMessageResponse,
    StaffDisputeResponse,
    StaffDocumentUploadResponse,
)
from app.services import disputes as service

router = APIRouter(prefix="/organizations/{org_id}/disputes", tags=["resolution-centre"])
Member = Annotated[StaffContext, Depends(org_member(*MEMBER_ROLES))]
Manager = Annotated[StaffContext, Depends(org_member(*MANAGER_ROLES))]
Approver = Annotated[StaffContext, Depends(org_member(*APPROVER_ROLES))]


@router.get("", response_model=Page[StaffDisputeResponse])
def list_disputes(ctx: Member, db: DB, status: Annotated[list[DisputeStatus] | None, Query()] = None,
                  category: Annotated[list[DisputeCategory] | None, Query()] = None,
                  priority: Annotated[list[Priority] | None, Query()] = None,
                  assigned_to: UUID | None = None, unassigned: bool = False,
                  invoice_id: UUID | None = None, customer_id: UUID | None = None,
                  cursor: str | None = None, limit: int = Limit):
    statement = select(Dispute).where(Dispute.organization_id == ctx.organization_id)
    if status:
        statement = statement.where(Dispute.status.in_(status))
    if category:
        statement = statement.where(Dispute.category.in_(category))
    if priority:
        statement = statement.where(Dispute.priority.in_(priority))
    if assigned_to:
        statement = statement.where(Dispute.assigned_to == assigned_to)
    if unassigned:
        statement = statement.where(Dispute.assigned_to.is_(None))
    if invoice_id:
        statement = statement.where(Dispute.invoice_id == invoice_id)
    if customer_id:
        statement = statement.where(Dispute.customer_id == customer_id)
    items, next_cursor = paginate(db, statement, Dispute, cursor, limit)
    return {"items": items, "next_cursor": next_cursor}


@router.get("/{dispute_id}", response_model=StaffDisputeDetail)
def get_dispute(dispute_id: UUID, ctx: Member, db: DB):
    return service.detail(db, service.get_dispute(db, ctx.organization_id, dispute_id))


@router.get("/{dispute_id}/history", response_model=list[AuditLogResponse])
def dispute_history(dispute_id: UUID, ctx: Member, db: DB):
    dispute = service.get_dispute(db, ctx.organization_id, dispute_id)
    return db.scalars(select(AuditLog).where(AuditLog.organization_id == ctx.organization_id,
                                             AuditLog.entity_type == "disputes",
                                             AuditLog.entity_id == dispute.id)
                      .order_by(AuditLog.created_at)).all()


@router.post("/{dispute_id}/assignment", response_model=StaffDisputeResponse)
def assign_dispute(dispute_id: UUID, body: DisputeAssignment, ctx: Manager, db: DB):
    dispute = service.get_dispute(db, ctx.organization_id, dispute_id, for_update=True)
    service.assign(db, dispute, staff_actor(ctx), body.assigned_to, body.priority)
    db.commit()
    return dispute


@router.post("/{dispute_id}/review", response_model=StaffDisputeResponse)
def start_review(dispute_id: UUID, ctx: Member, db: DB):
    dispute = service.get_dispute(db, ctx.organization_id, dispute_id, for_update=True)
    service.start_review(db, dispute, staff_actor(ctx))
    db.commit()
    return dispute


@router.post("/{dispute_id}/messages", response_model=StaffDisputeMessageResponse,
             status_code=201)
def post_message(dispute_id: UUID, body: DisputeMessageCreate, ctx: Member, db: DB):
    dispute = service.get_dispute(db, ctx.organization_id, dispute_id, for_update=True)
    message = service.add_message(db, dispute, staff_actor(ctx), body.body)
    db.commit()
    return message


@router.post("/{dispute_id}/request-information", response_model=StaffDisputeMessageResponse,
             status_code=201)
def request_information(dispute_id: UUID, body: InformationRequest, ctx: Member, db: DB):
    dispute = service.get_dispute(db, ctx.organization_id, dispute_id, for_update=True)
    message = service.request_information(db, dispute, staff_actor(ctx), body.body)
    db.commit()
    return message


@router.post("/{dispute_id}/document-requests", response_model=DocumentRequestResponse,
             status_code=201)
def create_document_request(dispute_id: UUID, body: DocumentRequestCreate, ctx: Member, db: DB):
    dispute = service.get_dispute(db, ctx.organization_id, dispute_id, for_update=True)
    request = service.create_document_request(db, dispute, staff_actor(ctx), body.description,
                                              body.due_date)
    db.commit()
    return request


@router.post("/{dispute_id}/document-requests/{request_id}/review",
             response_model=DocumentRequestResponse)
def review_document_request(dispute_id: UUID, request_id: UUID, body: DocumentRequestReview,
                            ctx: Member, db: DB):
    dispute = service.get_dispute(db, ctx.organization_id, dispute_id, for_update=True)
    request = service.review_document_request(db, dispute, request_id, staff_actor(ctx),
                                              body.decision, body.note)
    db.commit()
    return request


@router.post("/{dispute_id}/documents", response_model=StaffDocumentUploadResponse,
             status_code=201)
def upload_document(dispute_id: UUID, ctx: Member, db: DB, file: Annotated[UploadFile, File()],
                    note: Annotated[str | None, Form(max_length=2000)] = None,
                    document_request_id: Annotated[UUID | None, Form()] = None,
                    document_type: Annotated[DocumentType, Form()] = "dispute_evidence"):
    """Attach a PNG, JPEG, WebP or PDF (max 5 MB) to the dispute; stored in PostgreSQL."""
    content = read_upload(file)
    dispute = service.get_dispute(db, ctx.organization_id, dispute_id, for_update=True)
    document, message = service.upload_document(
        db, dispute, staff_actor(ctx), filename=file.filename or "document",
        content_type=file.content_type or "", content=content, note=note,
        document_request_id=document_request_id, document_type=document_type,
        max_bytes=upload_limit())
    db.commit()
    return {"document": document, "message": message}


@router.post("/{dispute_id}/resolve", response_model=StaffDisputeResponse)
def resolve_dispute(dispute_id: UUID, body: DisputeResolution, ctx: Approver, db: DB):
    dispute = service.get_dispute(db, ctx.organization_id, dispute_id, for_update=True)
    service.resolve(db, dispute, staff_actor(ctx), body.resolution, body.reason)
    db.commit()
    return dispute
