"""Upload -> extract (OCR, optional) -> human verification -> apply.

Extracted values live only in document_extractions. A person submits the verified values
(validated against strict schemas). Applying them creates records through the normal,
guarded paths: draft invoices (issued later by the usual flow), purchase orders, goods
receipts, *proposed* credit-note adjustments (approval still required) and pending
payment submissions (bank verification still required). Nothing here changes a balance.
"""

from datetime import date
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.integrations import ocr
from app.models import (
    Customer,
    DocumentExtraction,
    FinancialAdjustment,
    FinancialDocument,
    Invoice,
    InvoiceItem,
    Supplier,
)
from app.models.phase5 import EXTERNAL_METHODS
from app.schemas.business import InvoiceItemCreate
from app.services import external_payments, three_way
from app.services.audit import audit
from app.services.common import BadRequest, Conflict, NotFound, now
from app.services.documents import read_document, store_document
from app.services.invoices import recalculate

DOCUMENT_CONTENT_TYPES = {"application/pdf", "image/png", "image/jpeg"}
EXTRACTABLE_TYPES = ("invoice", "purchase_order", "delivery_receipt", "credit_note",
                     "payment_receipt")


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid")


class InvoiceLine(InvoiceItemCreate):
    model_config = ConfigDict(extra="forbid")
    product_code: str | None = Field(default=None, max_length=80)


class InvoiceData(Strict):
    kind: Literal["receivable", "payable"]
    customer_id: UUID | None = None
    supplier_id: UUID | None = None
    number: str = Field(min_length=1, max_length=80)
    issue_date: date | None = None
    due_date: date | None = None
    notes: str | None = Field(default=None, max_length=2000)
    items: list[InvoiceLine] = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def party(self):
        if (self.kind == "receivable") != (self.customer_id is not None) or \
                (self.kind == "payable") != (self.supplier_id is not None):
            raise ValueError("Receivable needs customer_id; payable needs supplier_id")
        return self


class PurchaseOrderData(Strict):
    supplier_id: UUID
    number: str = Field(min_length=1, max_length=80)
    order_date: date | None = None
    lines: list[three_way.POLineIn] = Field(min_length=1, max_length=500)


class DeliveryReceiptData(Strict):
    purchase_order_id: UUID
    number: str = Field(min_length=1, max_length=80)
    received_on: date
    lines: list[three_way.ReceiptLineIn] = Field(min_length=1, max_length=500)


class CreditNoteData(Strict):
    invoice_id: UUID
    amount_paise: int = Field(gt=0, le=10**12, description="Credit amount (reduces balance)")
    reason: str = Field(min_length=1, max_length=500)


class PaymentReceiptData(Strict):
    customer_id: UUID
    invoice_id: UUID | None = None
    method: Literal[EXTERNAL_METHODS]  # type: ignore[valid-type]
    amount_paise: int = Field(gt=0, le=10**12)
    paid_on: date
    reference: str = Field(min_length=6, max_length=100)
    payer_name: str | None = Field(default=None, max_length=200)


SCHEMAS: dict[str, type[BaseModel]] = {
    "invoice": InvoiceData, "purchase_order": PurchaseOrderData,
    "delivery_receipt": DeliveryReceiptData, "credit_note": CreditNoteData,
    "payment_receipt": PaymentReceiptData}


def upload(session: Session, organization_id: UUID, *, document_type: str, filename: str,
           content_type: str, content: bytes, actor_id: UUID,
           run_extraction: bool = True) -> DocumentExtraction:
    if document_type not in EXTRACTABLE_TYPES:
        raise BadRequest("Unsupported financial document type")
    document = store_document(session, organization_id, None, filename, content_type, content,
                              source="staff", uploaded_by=actor_id, document_type=document_type,
                              allowed=DOCUMENT_CONTENT_TYPES)
    extraction = DocumentExtraction(organization_id=organization_id, document_id=document.id,
                                    document_type=document_type, status="pending",
                                    created_by=actor_id)
    session.add(extraction)
    session.flush()
    audit(session, organization_id, "document.uploaded", "document_extraction", extraction.id,
          actor_id=actor_id, after={"document_id": str(document.id), "type": document_type,
                                    "sha256": document.sha256})
    if run_extraction:
        process(session, organization_id, extraction.id, actor_id, content=content)
    return extraction


def get(session: Session, organization_id: UUID, extraction_id: UUID, *,
        lock: bool = False) -> DocumentExtraction:
    query = select(DocumentExtraction).where(DocumentExtraction.organization_id
                                             == organization_id,
                                             DocumentExtraction.id == extraction_id)
    if lock:
        query = query.with_for_update()
    extraction = session.scalar(query)
    if extraction is None:
        raise NotFound("Document extraction not found")
    return extraction


def process(session: Session, organization_id: UUID, extraction_id: UUID, actor_id: UUID,
            content: bytes | None = None) -> DocumentExtraction:
    extraction = get(session, organization_id, extraction_id, lock=True)
    if extraction.status not in ("pending", "ocr_unavailable", "failed"):
        raise Conflict("Extraction already completed")
    if content is None:
        document = session.get(FinancialDocument, extraction.document_id)
        content = read_document(session, document)
    document = session.get(FinancialDocument, extraction.document_id)
    output = ocr.extract(content, document.content_type, extraction.document_type)
    extraction.extractor = output.extractor or "none"
    extraction.extractor_version = output.version
    if not output.available:
        extraction.status = "ocr_unavailable"
        extraction.error = f"OCR unavailable ({output.error}); enter the values manually"
    elif output.error:
        extraction.status = "failed"
        extraction.error = output.error
    else:
        extraction.status = "extracted"
        extraction.extracted = output.fields
        extraction.field_confidence = output.confidence
        extraction.error = None
    session.flush()
    audit(session, organization_id, "document.extraction_processed", "document_extraction",
          extraction.id, actor_id=actor_id,
          after={"status": extraction.status, "extractor": extraction.extractor,
                 "version": extraction.extractor_version})
    return extraction


def verify(session: Session, organization_id: UUID, extraction_id: UUID, data: dict,
           actor_id: UUID) -> DocumentExtraction:
    """A person confirms or corrects the values (manual entry when OCR is unavailable)."""
    extraction = get(session, organization_id, extraction_id, lock=True)
    if extraction.status in ("applied", "rejected"):
        raise Conflict("Extraction is closed")
    try:
        validated = SCHEMAS[extraction.document_type].model_validate(data)
    except ValidationError as exc:
        raise BadRequest(f"Verified values are invalid: {exc.errors()[0]['msg']}"[:300])
    extraction.verified_data = validated.model_dump(mode="json")
    extraction.verified_by = actor_id
    extraction.verified_at = now()
    extraction.status = "verified"
    session.flush()
    corrected = sorted(k for k, v in extraction.verified_data.items()
                       if (extraction.extracted or {}).get(k) != v)
    audit(session, organization_id, "document.extraction_verified", "document_extraction",
          extraction.id, actor_id=actor_id,
          after={"fields_differing_from_extraction": corrected[:50]})
    return extraction


def reject(session: Session, organization_id: UUID, extraction_id: UUID, actor_id: UUID,
           reason: str) -> DocumentExtraction:
    extraction = get(session, organization_id, extraction_id, lock=True)
    if extraction.status == "applied":
        raise Conflict("Applied extractions cannot be rejected")
    extraction.status = "rejected"
    extraction.error = reason[:500]
    audit(session, organization_id, "document.extraction_rejected", "document_extraction",
          extraction.id, actor_id=actor_id, after={"reason": reason})
    return extraction


def _party_exists(session: Session, organization_id: UUID, model, party_id: UUID) -> None:
    if not session.scalar(select(model.id).where(model.organization_id == organization_id,
                                                 model.id == party_id)):
        raise BadRequest(f"{model.__name__} not found in organization")


def apply(session: Session, organization_id: UUID, extraction_id: UUID,
          actor_id: UUID) -> DocumentExtraction:
    extraction = get(session, organization_id, extraction_id, lock=True)
    if extraction.status != "verified" or not extraction.verified_data:
        raise Conflict("Only verified values can be applied")
    data = SCHEMAS[extraction.document_type].model_validate(extraction.verified_data)
    kind, entity_id = _apply(session, organization_id, extraction, data, actor_id)
    extraction.status = "applied"
    extraction.applied_entity_type = kind
    extraction.applied_entity_id = entity_id
    session.flush()
    audit(session, organization_id, "document.extraction_applied", "document_extraction",
          extraction.id, actor_id=actor_id, after={"entity_type": kind,
                                                   "entity_id": str(entity_id)})
    return extraction


def _apply(session: Session, org: UUID, extraction: DocumentExtraction, data,
           actor_id: UUID) -> tuple[str, UUID]:
    if isinstance(data, InvoiceData):
        if data.customer_id:
            _party_exists(session, org, Customer, data.customer_id)
        else:
            _party_exists(session, org, Supplier, data.supplier_id)
        if session.scalar(select(Invoice.id).where(Invoice.organization_id == org,
                                                   Invoice.number == data.number.strip())):
            raise Conflict("Invoice number already exists; run the duplicate check")
        invoice = Invoice(organization_id=org, kind=data.kind, customer_id=data.customer_id,
                          supplier_id=data.supplier_id, number=data.number.strip(),
                          issue_date=data.issue_date, due_date=data.due_date, notes=data.notes,
                          status="draft", total_paise=0)
        session.add(invoice)
        session.flush()
        for position, item in enumerate(data.items):
            session.add(InvoiceItem(organization_id=org, invoice_id=invoice.id,
                                    description=item.description, quantity=item.quantity,
                                    unit_price_paise=item.unit_price_paise,
                                    discount_paise=item.discount_paise,
                                    tax_rate_bps=item.tax_rate_bps, position=position,
                                    product_code=item.product_code))
        recalculate(session, invoice)
        document = session.get(FinancialDocument, extraction.document_id)
        document.invoice_id = invoice.id
        audit(session, org, "invoice.created", "invoice", invoice.id, actor_id=actor_id,
              after={"source": "document_extraction", "extraction_id": str(extraction.id),
                     "status": "draft", "total_paise": invoice.total_paise})
        return "invoice", invoice.id
    if isinstance(data, PurchaseOrderData):
        po = three_way.create_purchase_order(session, org, supplier_id=data.supplier_id,
                                             number=data.number, order_date=data.order_date,
                                             lines=data.lines, actor_id=actor_id)
        return "purchase_order", po.id
    if isinstance(data, DeliveryReceiptData):
        receipt = three_way.record_goods_receipt(
            session, org, purchase_order_id=data.purchase_order_id, number=data.number,
            received_on=data.received_on, lines=data.lines, actor_id=actor_id,
            document_id=extraction.document_id)
        return "goods_receipt", receipt.id
    if isinstance(data, CreditNoteData):
        invoice = session.scalar(select(Invoice).where(Invoice.organization_id == org,
                                                       Invoice.id == data.invoice_id))
        if invoice is None or invoice.status == "void":
            raise BadRequest("Invoice not found or void")
        adjustment = FinancialAdjustment(organization_id=org, invoice_id=invoice.id,
                                         amount_paise=-data.amount_paise, status="proposed",
                                         reason=f"Credit note: {data.reason}"[:500])
        session.add(adjustment)
        session.flush()
        audit(session, org, "adjustment.proposed", "financial_adjustment", adjustment.id,
              actor_id=actor_id, after={"amount_paise": adjustment.amount_paise,
                                        "source": "credit_note_extraction"})
        return "financial_adjustment", adjustment.id
    if isinstance(data, PaymentReceiptData):
        _party_exists(session, org, Customer, data.customer_id)
        submission = external_payments.submit(
            session, org, data.customer_id, invoice_id=data.invoice_id, method=data.method,
            amount_paise=data.amount_paise, paid_on=data.paid_on, reference=data.reference,
            payer_name=data.payer_name, note="From verified payment receipt document",
            submitted_by_type="staff", submitted_by_user_id=actor_id,
            document_id=extraction.document_id)
        return "external_payment_submission", submission.id
    raise BadRequest("Unsupported document type")
