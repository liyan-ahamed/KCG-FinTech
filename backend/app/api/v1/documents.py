"""Financial document upload, metadata, viewing and download.

Staff routes check active membership of `{org_id}` in the database (non-members get 404).
Portal routes use the X-Portal-Token header and only reach the token's customer (and invoice,
when invoice-scoped). File bytes live in durable shared storage (app.integrations.storage)
and are only returned by the `/content` and `/download` routes, never inside JSON.
"""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Query, Request, UploadFile
from fastapi.responses import Response
from sqlalchemy import Select, and_, or_, select

from app.api.dependencies import DB, OrgContext, PortalCustomerContext, org_member, portal_customer
from app.api.v1.resolution_common import Limit, paginate, read_upload, upload_limit
from app.core import roles
from app.models import Dispute, FinancialDocument, Invoice
from app.schemas.resolution import (
    DocumentResponse,
    DocumentType,
    Page,
    StaffDocumentResponse,
    UploadDocumentType,
)
from app.services import audit
from app.services import documents as service
from app.services.portal import VISIBLE_STATUSES, portal_invoice

staff_router = APIRouter(prefix="/organizations/{org_id}/documents", tags=["documents"])
invoice_router = APIRouter(prefix="/organizations/{org_id}", tags=["documents"])
portal_router = APIRouter(prefix="/portal/documents", tags=["customer-portal"])
Reader = Annotated[OrgContext, Depends(org_member(*roles.READ))]
Writer = Annotated[OrgContext, Depends(org_member(*roles.WRITE))]
Portal = Annotated[PortalCustomerContext, Depends(portal_customer)]
CustomerDocumentType = Literal["purchase_order", "delivery_receipt", "payment_receipt", "other"]
AUDIT_FIELDS = ("filename", "content_type", "size_bytes", "sha256", "document_type",
                "invoice_id", "payment_id", "dispute_id", "source")


def _audit_after(document: FinancialDocument) -> dict:
    return audit.snapshot(document, AUDIT_FIELDS)


def _file_response(db, organization_id: UUID, document_id: UUID, statement: Select,
                   request: Request, disposition: str) -> Response:
    metadata = service.get_metadata(db, organization_id, document_id, statement)
    etag = f'"{metadata.sha256}"'
    headers = {"ETag": etag, "Cache-Control": "private, no-store",
               "X-Content-Type-Options": "nosniff",
               # Served bytes can never run script in our origin, even if opened directly.
               "Content-Security-Policy": "default-src 'none'; sandbox",
               "Content-Disposition": f'{disposition}; filename="{metadata.filename}"'}
    if request.headers.get("if-none-match") == etag:
        return Response(status_code=304, headers=headers)
    document, content = service.load_content(db, organization_id, document_id, statement)
    return Response(content=content, media_type=document.content_type, headers=headers)


# Staff ----------------------------------------------------------------------------------------

@staff_router.post("", response_model=StaffDocumentResponse, status_code=201)
def upload_document(ctx: Writer, db: DB, file: Annotated[UploadFile, File()],
                    document_type: Annotated[UploadDocumentType, Form()] = "other",
                    invoice_id: Annotated[UUID | None, Form()] = None,
                    payment_id: Annotated[UUID | None, Form()] = None):
    """Upload a PNG, JPG/JPEG, WebP or PDF (max 5 MB) and link it to an invoice and/or
    payment. Invoice copies, purchase orders, delivery receipts and credit notes require
    `invoice_id`; payment receipts require `payment_id` or `invoice_id`. Dispute evidence is
    uploaded through `POST /organizations/{org_id}/disputes/{id}/documents` so the dispute
    thread records it; documents for OCR extraction through `POST .../document-extractions`."""
    service.require_links(document_type, service.DocumentLinks(invoice_id=invoice_id,
                                                               payment_id=payment_id))
    content = read_upload(file)
    document = service.store_document(
        db, ctx.organization_id, invoice_id, file.filename, file.content_type, content,
        source="staff", uploaded_by=ctx.user_id, document_type=document_type,
        payment_id=payment_id, max_bytes=upload_limit(), strict=True)
    audit.record(db, action="document.uploaded", entity_type="financial_document",
                 entity_id=document.id, organization_id=ctx.organization_id,
                 actor_id=ctx.user_id, after=_audit_after(document))
    db.commit()
    return document


@invoice_router.post("/invoices/{invoice_id}/documents", response_model=StaffDocumentResponse,
                     status_code=201)
def upload_invoice_document(invoice_id: UUID, ctx: Writer, db: DB,
                            file: Annotated[UploadFile, File()],
                            document_type: Annotated[UploadDocumentType, Form()] = "invoice",
                            payment_id: Annotated[UUID | None, Form()] = None):
    """Planned-contract route: same as `POST /documents` with the invoice from the path."""
    return upload_document(ctx, db, file, document_type, invoice_id, payment_id)


@staff_router.get("", response_model=Page[StaffDocumentResponse])
def list_documents(ctx: Reader, db: DB, invoice_id: UUID | None = None,
                   payment_id: UUID | None = None, dispute_id: UUID | None = None,
                   document_type: Annotated[list[DocumentType] | None, Query()] = None,
                   source: Literal["staff", "customer"] | None = None,
                   cursor: str | None = None, limit: int = Limit):
    """Metadata only, newest first, `{items,next_cursor}`."""
    statement = service.metadata_query(ctx.organization_id)
    for column, value in ((FinancialDocument.invoice_id, invoice_id),
                          (FinancialDocument.payment_id, payment_id),
                          (FinancialDocument.dispute_id, dispute_id),
                          (FinancialDocument.source, source)):
        if value is not None:
            statement = statement.where(column == value)
    if document_type:
        statement = statement.where(FinancialDocument.document_type.in_(document_type))
    items, next_cursor = paginate(db, statement, FinancialDocument, cursor, limit)
    return {"items": items, "next_cursor": next_cursor}


@staff_router.get("/{document_id}", response_model=StaffDocumentResponse)
def get_document(document_id: UUID, ctx: Reader, db: DB):
    return service.get_metadata(db, ctx.organization_id, document_id)


@staff_router.get("/{document_id}/content", response_class=Response,
                  responses={200: {"description": "File bytes, inline"}, 304: {}})
def view_document(document_id: UUID, ctx: Reader, db: DB, request: Request):
    """Inline view (e.g. an image preview or the browser PDF viewer)."""
    return _file_response(db, ctx.organization_id, document_id,
                          service.metadata_query(ctx.organization_id), request, "inline")


@staff_router.get("/{document_id}/download", response_class=Response,
                  responses={200: {"description": "File bytes as an attachment"}, 304: {}})
def download_document(document_id: UUID, ctx: Reader, db: DB, request: Request):
    response = _file_response(db, ctx.organization_id, document_id,
                              service.metadata_query(ctx.organization_id), request,
                              "attachment")
    if response.status_code == 200:
        audit.record(db, action="document.downloaded", entity_type="financial_document",
                     entity_id=document_id, organization_id=ctx.organization_id,
                     actor_id=ctx.user_id)
        db.commit()
    return response


# Customer portal ------------------------------------------------------------------------------

def _portal_query(ctx: PortalCustomerContext) -> Select:
    """Documents on the customer's own disputes, plus documents the customer uploaded."""
    disputes = select(Dispute.id).where(Dispute.organization_id == ctx.organization_id,
                                        Dispute.customer_id == ctx.customer_id)
    invoices = select(Invoice.id).where(Invoice.organization_id == ctx.organization_id,
                                        Invoice.customer_id == ctx.customer_id,
                                        Invoice.kind == "receivable",
                                        Invoice.status.in_(VISIBLE_STATUSES))
    if ctx.invoice_id is not None:
        disputes = disputes.where(Dispute.invoice_id == ctx.invoice_id)
        invoices = invoices.where(Invoice.id == ctx.invoice_id)
    return service.metadata_query(ctx.organization_id).where(or_(
        FinancialDocument.dispute_id.in_(disputes),
        and_(FinancialDocument.source == "customer",
             FinancialDocument.invoice_id.in_(invoices))))


@portal_router.post("", response_model=DocumentResponse, status_code=201)
def portal_upload_document(ctx: Portal, db: DB, file: Annotated[UploadFile, File()],
                           invoice_id: Annotated[UUID, Form()],
                           document_type: Annotated[CustomerDocumentType, Form()] = "other"):
    """Customer upload for an issued invoice in the token's scope (purchase order, delivery
    receipt, payment receipt or other). PNG, JPG/JPEG, WebP or PDF, max 5 MB."""
    portal_invoice(db, ctx.organization_id, ctx.customer_id, ctx.invoice_id, invoice_id,
                   writable=True)
    content = read_upload(file)
    document = service.store_document(
        db, ctx.organization_id, invoice_id, file.filename, file.content_type, content,
        source="customer", uploaded_by=None, document_type=document_type,
        max_bytes=upload_limit(), strict=True)
    audit.record(db, action="portal.document_uploaded", entity_type="financial_document",
                 entity_id=document.id, organization_id=ctx.organization_id,
                 after={**_audit_after(document), "portal_token_id": str(ctx.token_id)})
    db.commit()
    return document


@portal_router.get("", response_model=Page[DocumentResponse])
def portal_list_documents(ctx: Portal, db: DB, invoice_id: UUID | None = None,
                          dispute_id: UUID | None = None, cursor: str | None = None,
                          limit: int = Limit):
    statement = _portal_query(ctx)
    if invoice_id is not None:
        statement = statement.where(FinancialDocument.invoice_id == invoice_id)
    if dispute_id is not None:
        statement = statement.where(FinancialDocument.dispute_id == dispute_id)
    items, next_cursor = paginate(db, statement, FinancialDocument, cursor, limit)
    return {"items": items, "next_cursor": next_cursor}


@portal_router.get("/{document_id}", response_model=DocumentResponse)
def portal_get_document(document_id: UUID, ctx: Portal, db: DB):
    return service.get_metadata(db, ctx.organization_id, document_id, _portal_query(ctx))


@portal_router.get("/{document_id}/content", response_class=Response,
                   responses={200: {"description": "File bytes, inline"}, 304: {}})
def portal_view_document(document_id: UUID, ctx: Portal, db: DB, request: Request):
    return _file_response(db, ctx.organization_id, document_id, _portal_query(ctx), request,
                          "inline")


@portal_router.get("/{document_id}/download", response_class=Response,
                   responses={200: {"description": "File bytes as an attachment"}, 304: {}})
def portal_download_document(document_id: UUID, ctx: Portal, db: DB, request: Request):
    response = _file_response(db, ctx.organization_id, document_id, _portal_query(ctx),
                              request, "attachment")
    if response.status_code == 200:
        audit.record(db, action="portal.document_downloaded", entity_type="financial_document",
                     entity_id=document_id, organization_id=ctx.organization_id,
                     after={"portal_token_id": str(ctx.token_id)})
        db.commit()
    return response

