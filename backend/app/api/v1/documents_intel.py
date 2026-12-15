"""Financial document upload/extraction/verification, duplicate invoice warnings,
credit-note approval, procurement and three-way verification (staff only)."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Response, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.dependencies import OrgContext, org_member
from app.api.v1.resolution_common import Limit, paginate, read_upload
from app.core import roles
from app.db.session import get_db
from app.integrations.duplicates import InvoiceDocument
from app.models import (
    Customer,
    DocumentExtraction,
    FinancialAdjustment,
    FinancialDocument,
    GoodsReceipt,
    Invoice,
    PurchaseOrder,
    Supplier,
)
from app.schemas.reconciliation import (
    DuplicateCheckDraft,
    DuplicateCheckOut,
    DuplicateWarningOut,
    ExtractionOut,
    GoodsReceiptCreate,
    POCreate,
    Reason,
    ResolveNote,
    ThreeWayOut,
    ThreeWayRequest,
    VerifyExtraction,
)
from app.services import document_extraction as docs
from app.services import duplicates, three_way
from app.services.allocations import AllocationError, approve_adjustment
from app.services.audit import audit
from app.services.common import BadRequest, Conflict, NotFound
from app.services.documents import read_document

router = APIRouter(prefix="/organizations/{org_id}", tags=["documents and procurement"])
Db = Annotated[Session, Depends(get_db)]
Member = Annotated[OrgContext, Depends(org_member(*roles.READ))]
Writer = Annotated[OrgContext, Depends(org_member(*roles.WRITE))]
Finance = Annotated[OrgContext, Depends(org_member(*roles.FINANCE))]
Manager = Annotated[OrgContext, Depends(org_member(*roles.MANAGE))]


# -- documents ------------------------------------------------------------------------------

@router.post("/financial-documents", response_model=ExtractionOut, status_code=201)
def upload_document(ctx: Writer, db: Db, file: Annotated[UploadFile, File()],
                    document_type: Annotated[str, Form(max_length=30)],
                    extract: Annotated[bool, Form()] = True):
    """PDF/PNG/JPEG invoice, purchase order, delivery receipt, credit note or payment
    receipt. Stored durably; extracted values stay unverified until a person confirms."""
    extraction = docs.upload(db, ctx.organization_id, document_type=document_type,
                             filename=file.filename or "document",
                             content_type=file.content_type or "", content=read_upload(file),
                             actor_id=ctx.user_id, run_extraction=extract)
    db.commit()
    return extraction


@router.get("/financial-documents/{document_id}/content")
def document_content(document_id: UUID, ctx: Member, db: Db):
    document = db.scalar(select(FinancialDocument).where(
        FinancialDocument.organization_id == ctx.organization_id,
        FinancialDocument.id == document_id))
    if document is None:
        raise NotFound("Document not found")
    return Response(content=read_document(db, document), media_type=document.content_type,
                    headers={"Content-Disposition": f'attachment; filename="{document.filename}"',
                             "X-Content-Type-Options": "nosniff"})


@router.get("/document-extractions", response_model=dict)
def list_extractions(ctx: Member, db: Db, status: str | None = None,
                     document_type: str | None = None, cursor: str | None = None,
                     limit: int = Limit):
    stmt = select(DocumentExtraction).where(DocumentExtraction.organization_id
                                            == ctx.organization_id)
    if status:
        stmt = stmt.where(DocumentExtraction.status == status)
    if document_type:
        stmt = stmt.where(DocumentExtraction.document_type == document_type)
    rows, next_cursor = paginate(db, stmt, DocumentExtraction, cursor, limit)
    return {"items": [ExtractionOut.model_validate(r).model_dump(mode="json") for r in rows],
            "next_cursor": next_cursor}


@router.get("/document-extractions/{extraction_id}", response_model=ExtractionOut)
def get_extraction(extraction_id: UUID, ctx: Member, db: Db):
    return docs.get(db, ctx.organization_id, extraction_id)


@router.post("/document-extractions/{extraction_id}/process", response_model=ExtractionOut)
def process_extraction(extraction_id: UUID, ctx: Writer, db: Db):
    """Retry extraction, e.g. after the OCR service becomes available."""
    extraction = docs.process(db, ctx.organization_id, extraction_id, ctx.user_id)
    db.commit()
    return extraction


@router.post("/document-extractions/{extraction_id}/verify", response_model=ExtractionOut)
def verify_extraction(extraction_id: UUID, body: VerifyExtraction, ctx: Finance, db: Db):
    extraction = docs.verify(db, ctx.organization_id, extraction_id, body.data, ctx.user_id)
    db.commit()
    return extraction


@router.post("/document-extractions/{extraction_id}/apply", response_model=ExtractionOut)
def apply_extraction(extraction_id: UUID, ctx: Finance, db: Db):
    extraction = docs.apply(db, ctx.organization_id, extraction_id, ctx.user_id)
    db.commit()
    return extraction


@router.post("/document-extractions/{extraction_id}/reject", response_model=ExtractionOut)
def reject_extraction(extraction_id: UUID, body: Reason, ctx: Finance, db: Db):
    extraction = docs.reject(db, ctx.organization_id, extraction_id, ctx.user_id, body.reason)
    db.commit()
    return extraction


# -- credit notes (proposed adjustments) ----------------------------------------------------

@router.post("/financial-adjustments/{adjustment_id}/approve", response_model=dict)
def approve_credit(adjustment_id: UUID, ctx: Manager, db: Db):
    """Owner/admin approval of a proposed adjustment (e.g. a verified credit note)."""
    try:
        adjustment = approve_adjustment(db, ctx.organization_id, adjustment_id, ctx.user_id)
    except AllocationError as exc:
        raise Conflict(str(exc))
    audit(db, ctx.organization_id, "adjustment.approved", "financial_adjustment", adjustment.id,
          actor_id=ctx.user_id, after={"amount_paise": adjustment.amount_paise})
    db.commit()
    return {"id": str(adjustment.id), "status": adjustment.status,
            "amount_paise": adjustment.amount_paise, "invoice_id": str(adjustment.invoice_id)}


@router.post("/financial-adjustments/{adjustment_id}/reject", response_model=dict)
def reject_credit(adjustment_id: UUID, body: Reason, ctx: Manager, db: Db):
    adjustment = db.scalar(select(FinancialAdjustment).where(
        FinancialAdjustment.organization_id == ctx.organization_id,
        FinancialAdjustment.id == adjustment_id).with_for_update())
    if adjustment is None or adjustment.status != "proposed":
        raise NotFound("Proposed adjustment not found")
    adjustment.status = "rejected"
    audit(db, ctx.organization_id, "adjustment.rejected", "financial_adjustment", adjustment.id,
          actor_id=ctx.user_id, after={"reason": body.reason})
    db.commit()
    return {"id": str(adjustment.id), "status": adjustment.status}


# -- duplicate invoices ---------------------------------------------------------------------

def _duplicate_out(db: Session, ctx: OrgContext, result) -> DuplicateCheckOut:
    numbers = dict(db.execute(select(Invoice.id, Invoice.number).where(
        Invoice.organization_id == ctx.organization_id,
        Invoice.id.in_([w.invoice_id for w in result.warnings]))).all())
    return DuplicateCheckOut(
        warnings=[DuplicateWarningOut(invoice_id=w.invoice_id,
                                      invoice_number=numbers.get(w.invoice_id),
                                      score=w.score, factors=w.factors)
                  for w in result.warnings],
        engine=result.engine, version=result.version, fallback_reason=result.fallback_reason)


@router.get("/invoices/{invoice_id}/duplicate-check", response_model=DuplicateCheckOut)
def invoice_duplicate_check(invoice_id: UUID, ctx: Member, db: Db):
    return _duplicate_out(db, ctx, duplicates.check_invoice(db, ctx.organization_id,
                                                            invoice_id))


@router.post("/invoices/duplicate-check", response_model=DuplicateCheckOut)
def draft_duplicate_check(body: DuplicateCheckDraft, ctx: Member, db: Db):
    """Check a draft (e.g. extracted values) before creating it."""
    party_id = body.customer_id if body.kind == "receivable" else body.supplier_id
    model = Customer if body.kind == "receivable" else Supplier
    name = None
    if party_id is not None:
        name = db.scalar(select(model.name).where(model.organization_id == ctx.organization_id,
                                                  model.id == party_id))
        if name is None:
            raise BadRequest("Counterparty not found in organization")
    target = InvoiceDocument(number=body.number, counterparty_id=party_id,
                             counterparty_name=name, total_paise=body.total_paise,
                             issue_date=body.issue_date, text=body.text)
    return _duplicate_out(db, ctx, duplicates.check(db, ctx.organization_id, target, body.kind))


# -- procurement and three-way verification -------------------------------------------------

def _po_view(db: Session, po: PurchaseOrder) -> dict:
    receipts = db.scalars(select(GoodsReceipt).where(
        GoodsReceipt.organization_id == po.organization_id,
        GoodsReceipt.purchase_order_id == po.id).order_by(GoodsReceipt.received_on)).all()
    return {"id": str(po.id), "supplier_id": str(po.supplier_id), "number": po.number,
            "order_date": po.order_date.isoformat() if po.order_date else None,
            "status": po.status, "notes": po.notes,
            "lines": [{"product_code": line.product_code, "description": line.description,
                       "quantity": line.quantity, "unit_price_paise": line.unit_price_paise,
                       "tax_rate_bps": line.tax_rate_bps}
                      for line in three_way.po_lines(db, po)],
            "received_quantities": three_way.received_quantities(db, po),
            "goods_receipts": [{"id": str(r.id), "number": r.number,
                                "received_on": r.received_on.isoformat()} for r in receipts]}


@router.post("/purchase-orders", response_model=dict, status_code=201)
def create_po(body: POCreate, ctx: Writer, db: Db):
    po = three_way.create_purchase_order(db, ctx.organization_id, supplier_id=body.supplier_id,
                                         number=body.number, order_date=body.order_date,
                                         lines=body.lines, actor_id=ctx.user_id,
                                         notes=body.notes)
    db.commit()
    return _po_view(db, po)


@router.get("/purchase-orders", response_model=dict)
def list_pos(ctx: Member, db: Db, supplier_id: UUID | None = None, cursor: str | None = None,
             limit: int = Limit):
    stmt = select(PurchaseOrder).where(PurchaseOrder.organization_id == ctx.organization_id)
    if supplier_id:
        stmt = stmt.where(PurchaseOrder.supplier_id == supplier_id)
    rows, next_cursor = paginate(db, stmt, PurchaseOrder, cursor, limit)
    return {"items": [_po_view(db, po) for po in rows], "next_cursor": next_cursor}


@router.get("/purchase-orders/{po_id}", response_model=dict)
def get_po(po_id: UUID, ctx: Member, db: Db):
    return _po_view(db, three_way.get_po(db, ctx.organization_id, po_id))


@router.post("/purchase-orders/{po_id}/goods-receipts", response_model=dict, status_code=201)
def record_receipt(po_id: UUID, body: GoodsReceiptCreate, ctx: Writer, db: Db):
    three_way.record_goods_receipt(db, ctx.organization_id, purchase_order_id=po_id,
                                   number=body.number, received_on=body.received_on,
                                   lines=body.lines, actor_id=ctx.user_id)
    db.commit()
    return _po_view(db, three_way.get_po(db, ctx.organization_id, po_id))


@router.post("/invoices/{invoice_id}/three-way-check", response_model=ThreeWayOut,
             status_code=201)
def three_way_check(invoice_id: UUID, body: ThreeWayRequest, ctx: Finance, db: Db):
    match = three_way.run_check(db, ctx.organization_id, invoice_id, body.purchase_order_id,
                                ctx.user_id, body.item_product_codes)
    db.commit()
    return match


@router.get("/invoices/{invoice_id}/three-way-check", response_model=ThreeWayOut)
def get_three_way(invoice_id: UUID, ctx: Member, db: Db):
    return three_way.current_match(db, ctx.organization_id, invoice_id)


@router.post("/three-way-matches/{match_id}/resolve", response_model=ThreeWayOut)
def resolve_three_way(match_id: UUID, body: ResolveNote, ctx: Manager, db: Db):
    match = three_way.resolve(db, ctx.organization_id, match_id, ctx.user_id, body.note)
    db.commit()
    return match


@router.get("/invoices/{invoice_id}/payment-readiness", response_model=dict)
def payment_readiness(invoice_id: UUID, ctx: Member, db: Db):
    return three_way.payment_readiness(db, ctx.organization_id, invoice_id)
