from datetime import UTC, date, datetime
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select

from app.api.dependencies import DB, OrgContext, org_member
from app.api.pagination import DEFAULT_LIMIT, MAX_LIMIT
from app.api.v1.invoice_views import detail, invoice_page
from app.core import roles
from app.models import Customer, Invoice, InvoiceItem, Supplier
from app.schemas.business import (
    InvoiceCreate,
    InvoiceDetailResponse,
    InvoiceItemCreate,
    InvoiceItemUpdate,
    InvoicePaymentEntry,
    InvoiceResponse,
    InvoiceUpdate,
    InvoiceVoid,
    Page,
)
from app.services import audit
from app.services import invoices as svc
from app.services.transitions import require_transition

router = APIRouter(prefix="/organizations/{org_id}/invoices", tags=["invoices"])
Reader = Annotated[OrgContext, Depends(org_member(*roles.READ))]
Writer = Annotated[OrgContext, Depends(org_member(*roles.WRITE))]
Manager = Annotated[OrgContext, Depends(org_member(*roles.MANAGE))]
FIELDS = ("kind", "customer_id", "supplier_id", "number", "issue_date", "due_date", "status",
          "subtotal_paise", "discount_paise", "tax_paise", "total_paise", "notes", "issued_at",
          "voided_at", "void_reason")


def _load(db, ctx: OrgContext, invoice_id: UUID, lock: bool = False) -> Invoice:
    stmt = select(Invoice).where(Invoice.organization_id == ctx.organization_id,
                                 Invoice.id == invoice_id)
    invoice = db.scalar(stmt.with_for_update() if lock else stmt)
    if invoice is None:
        raise HTTPException(status_code=404, detail="Invoice not found")
    return invoice


def _require_draft(invoice: Invoice) -> None:
    if invoice.status != "draft":
        raise HTTPException(status_code=409, detail="Only draft invoices can be modified")


def _check_party(db, ctx: OrgContext, kind: str, customer_id: UUID | None,
                 supplier_id: UUID | None) -> None:
    model, party_id = (Customer, customer_id) if kind == "receivable" else (Supplier, supplier_id)
    party = db.scalar(select(model).where(model.organization_id == ctx.organization_id,
                                          model.id == party_id))
    if party is None:
        raise HTTPException(status_code=404, detail=f"{model.__name__} not found")
    if party.archived_at is not None:
        raise HTTPException(status_code=409, detail=f"{model.__name__} is archived")


def _check_number(db, ctx: OrgContext, number: str, exclude: UUID | None = None) -> None:
    stmt = select(Invoice.id).where(Invoice.organization_id == ctx.organization_id,
                                    Invoice.number == number)
    if exclude:
        stmt = stmt.where(Invoice.id != exclude)
    if db.scalar(stmt):
        raise HTTPException(status_code=409, detail="Invoice number is already in use")


def _add_items(db, invoice: Invoice, items: list[InvoiceItemCreate], start: int = 0) -> None:
    for offset, item in enumerate(items):
        db.add(InvoiceItem(organization_id=invoice.organization_id, invoice_id=invoice.id,
                           position=start + offset, **item.model_dump()))


def _recalculate(db, invoice: Invoice) -> None:
    try:
        svc.recalculate(db, invoice)
    except svc.InvoiceRuleError as exc:
        raise HTTPException(status_code=422, detail=str(exc))


def _audit(db, ctx: OrgContext, action: str, invoice: Invoice, before: dict | None) -> None:
    audit.record(db, action=action, entity_type="invoice", entity_id=invoice.id,
                 organization_id=ctx.organization_id, actor_id=ctx.user.id, before=before,
                 after=audit.snapshot(invoice, FIELDS))


@router.get("", response_model=Page[InvoiceResponse])
def list_invoices(ctx: Reader, db: DB,
                  kind: Literal["receivable", "payable"] | None = None,
                  status_filter: Annotated[Literal["draft", "issued", "void"] | None,
                                           Query(alias="status")] = None,
                  payment_status: Literal["unpaid", "partially_paid", "paid"] | None = None,
                  customer_id: UUID | None = None, supplier_id: UUID | None = None,
                  q: Annotated[str | None, Query(max_length=80,
                                                 description="Invoice number contains")] = None,
                  due_from: date | None = None, due_to: date | None = None,
                  overdue: bool | None = None,
                  limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
                  cursor: str | None = None):
    stmt = select(Invoice).where(Invoice.organization_id == ctx.organization_id)
    for column, value in ((Invoice.kind, kind), (Invoice.status, status_filter),
                          (Invoice.customer_id, customer_id), (Invoice.supplier_id, supplier_id)):
        if value is not None:
            stmt = stmt.where(column == value)
    if q:
        stmt = stmt.where(Invoice.number.ilike(f"%{q.strip()}%"))
    if due_from:
        stmt = stmt.where(Invoice.due_date >= due_from)
    if due_to:
        stmt = stmt.where(Invoice.due_date <= due_to)
    due = Invoice.total_paise + svc.adjusted_expr
    if payment_status == "paid":
        stmt = stmt.where(svc.paid_expr >= due)
    elif payment_status == "partially_paid":
        stmt = stmt.where(svc.paid_expr > 0, svc.paid_expr < due)
    elif payment_status == "unpaid":
        stmt = stmt.where(svc.paid_expr <= 0, due > 0)
    if overdue is not None:
        is_overdue = ((Invoice.status == "issued") & (Invoice.due_date < svc.today())
                      & (svc.outstanding_expr > 0))
        stmt = stmt.where(is_overdue if overdue else ~is_overdue | Invoice.due_date.is_(None))
    return invoice_page(db, ctx.organization_id, stmt, limit, cursor)


@router.post("", response_model=InvoiceDetailResponse, status_code=status.HTTP_201_CREATED)
def create_invoice(body: InvoiceCreate, ctx: Writer, db: DB):
    _check_party(db, ctx, body.kind, body.customer_id, body.supplier_id)
    _check_number(db, ctx, body.number)
    invoice = Invoice(organization_id=ctx.organization_id, kind=body.kind,
                      customer_id=body.customer_id, supplier_id=body.supplier_id,
                      number=body.number.strip(), issue_date=body.issue_date,
                      due_date=body.due_date, notes=body.notes, status="draft", total_paise=0)
    db.add(invoice)
    db.flush()
    _add_items(db, invoice, body.items)
    _recalculate(db, invoice)
    _audit(db, ctx, "invoice.created", invoice, None)
    db.commit()
    return detail(db, invoice)


@router.get("/{invoice_id}", response_model=InvoiceDetailResponse)
def get_invoice(invoice_id: UUID, ctx: Reader, db: DB):
    return detail(db, _load(db, ctx, invoice_id))


@router.patch("/{invoice_id}", response_model=InvoiceDetailResponse)
def update_invoice(invoice_id: UUID, body: InvoiceUpdate, ctx: Writer, db: DB):
    invoice = _load(db, ctx, invoice_id, lock=True)
    _require_draft(invoice)
    before = audit.snapshot(invoice, FIELDS)
    changes = body.model_dump(exclude_unset=True, exclude={"items"})
    if any(changes.get(f, "") is None for f in ("number",)):
        raise HTTPException(status_code=422, detail="number cannot be null")
    party_field = "customer_id" if invoice.kind == "receivable" else "supplier_id"
    other_field = "supplier_id" if invoice.kind == "receivable" else "customer_id"
    if changes.get(other_field) is not None:
        raise HTTPException(status_code=422,
                            detail=f"{other_field} is not valid for a {invoice.kind} invoice")
    changes.pop(other_field, None)
    if party_field in changes:
        if changes[party_field] is None:
            raise HTTPException(status_code=422, detail=f"{party_field} cannot be null")
        _check_party(db, ctx, invoice.kind, changes.get("customer_id"), changes.get("supplier_id"))
    if "number" in changes:
        changes["number"] = changes["number"].strip()
        _check_number(db, ctx, changes["number"], exclude=invoice.id)
    for field, value in changes.items():
        setattr(invoice, field, value)
    if invoice.issue_date and invoice.due_date and invoice.due_date < invoice.issue_date:
        raise HTTPException(status_code=422, detail="due_date must not precede issue_date")
    if body.items is not None:
        for item in svc.load_items(db, invoice):
            db.delete(item)
        db.flush()
        _add_items(db, invoice, body.items)
    _recalculate(db, invoice)
    _audit(db, ctx, "invoice.updated", invoice, before)
    db.commit()
    return detail(db, invoice)


def _load_item(db, invoice: Invoice, item_id: UUID) -> InvoiceItem:
    item = db.scalar(select(InvoiceItem).where(InvoiceItem.organization_id == invoice.organization_id,
                                               InvoiceItem.invoice_id == invoice.id,
                                               InvoiceItem.id == item_id))
    if item is None:
        raise HTTPException(status_code=404, detail="Invoice item not found")
    return item


@router.post("/{invoice_id}/items", response_model=InvoiceDetailResponse,
             status_code=status.HTTP_201_CREATED)
def add_item(invoice_id: UUID, body: InvoiceItemCreate, ctx: Writer, db: DB):
    invoice = _load(db, ctx, invoice_id, lock=True)
    _require_draft(invoice)
    before = audit.snapshot(invoice, FIELDS)
    items = svc.load_items(db, invoice)
    _add_items(db, invoice, [body], start=max((i.position for i in items), default=-1) + 1)
    _recalculate(db, invoice)
    _audit(db, ctx, "invoice.item_added", invoice, before)
    db.commit()
    return detail(db, invoice)


@router.patch("/{invoice_id}/items/{item_id}", response_model=InvoiceDetailResponse)
def update_item(invoice_id: UUID, item_id: UUID, body: InvoiceItemUpdate, ctx: Writer, db: DB):
    invoice = _load(db, ctx, invoice_id, lock=True)
    _require_draft(invoice)
    item = _load_item(db, invoice, item_id)
    before = audit.snapshot(invoice, FIELDS)
    for field, value in body.model_dump(exclude_unset=True).items():
        if value is None:
            raise HTTPException(status_code=422, detail=f"{field} cannot be null")
        setattr(item, field, value)
    _recalculate(db, invoice)
    _audit(db, ctx, "invoice.item_updated", invoice, before)
    db.commit()
    return detail(db, invoice)


@router.delete("/{invoice_id}/items/{item_id}", response_model=InvoiceDetailResponse)
def delete_item(invoice_id: UUID, item_id: UUID, ctx: Writer, db: DB):
    invoice = _load(db, ctx, invoice_id, lock=True)
    _require_draft(invoice)
    db.delete(_load_item(db, invoice, item_id))
    before = audit.snapshot(invoice, FIELDS)
    _recalculate(db, invoice)
    _audit(db, ctx, "invoice.item_removed", invoice, before)
    db.commit()
    return detail(db, invoice)


@router.post("/{invoice_id}/issue", response_model=InvoiceDetailResponse)
def issue_invoice(invoice_id: UUID, ctx: Writer, db: DB):
    invoice = _load(db, ctx, invoice_id, lock=True)
    try:
        require_transition("invoice", invoice.status, "issued")
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    _recalculate(db, invoice)
    if not svc.load_items(db, invoice):
        raise HTTPException(status_code=409, detail="Invoice needs at least one item")
    if invoice.total_paise <= 0:
        raise HTTPException(status_code=409, detail="Invoice total must be positive to issue")
    _check_party(db, ctx, invoice.kind, invoice.customer_id, invoice.supplier_id)
    before = audit.snapshot(invoice, FIELDS)
    now = datetime.now(UTC)
    invoice.issue_date = invoice.issue_date or now.date()
    if invoice.due_date and invoice.due_date < invoice.issue_date:
        raise HTTPException(status_code=409, detail="due_date precedes issue_date")
    invoice.status, invoice.issued_at = "issued", now
    db.flush()
    _audit(db, ctx, "invoice.issued", invoice, before)
    db.commit()
    return detail(db, invoice)


@router.post("/{invoice_id}/void", response_model=InvoiceDetailResponse)
def void_invoice(invoice_id: UUID, body: InvoiceVoid, ctx: Manager, db: DB):
    """Cancel an invoice. Refused while active payment allocations exist (reverse them first)."""
    invoice = _load(db, ctx, invoice_id, lock=True)
    try:
        require_transition("invoice", invoice.status, "void")
    except ValueError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    if svc.has_active_allocations(db, invoice):
        raise HTTPException(status_code=409,
                            detail="Invoice has active payment allocations; reverse them first")
    before = audit.snapshot(invoice, FIELDS)
    invoice.status, invoice.voided_at = "void", datetime.now(UTC)
    invoice.void_reason = body.reason.strip()
    db.flush()
    _audit(db, ctx, "invoice.voided", invoice, before)
    db.commit()
    return detail(db, invoice)


@router.get("/{invoice_id}/payments", response_model=list[InvoicePaymentEntry])
def invoice_payments(invoice_id: UUID, ctx: Reader, db: DB):
    invoice = _load(db, ctx, invoice_id)
    return svc.payment_history(db, ctx.organization_id, invoice.id)

