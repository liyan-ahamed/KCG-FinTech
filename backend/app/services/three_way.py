"""Purchase orders, goods receipts and three-way invoice verification.

A supplier (payable) invoice is compared with its purchase order and every goods receipt
recorded against that order:

- product identifiers (invoice lines map to PO lines by product code, else by description)
- ordered, received and invoiced quantities (cumulative across invoices of the same PO,
  so partial deliveries invoiced in parts are supported)
- unit prices (tolerance THREE_WAY_PRICE_TOLERANCE_BPS) and tax rates
- the invoice total including approved adjustments against the expected total

Blocking discrepancies put the invoice on payment hold until a manager resolves them with a
written reason, or the documents are corrected and the check re-run. Nothing here approves
or executes a payment.
"""

from uuid import UUID

from pydantic import BaseModel, Field
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import (
    FinancialAdjustment,
    GoodsReceipt,
    GoodsReceiptLine,
    Invoice,
    InvoiceItem,
    PurchaseOrder,
    PurchaseOrderLine,
    Supplier,
    ThreeWayMatch,
)
from app.services.audit import audit
from app.services.common import BadRequest, Conflict, NotFound, now
from app.services.invoices import line_amounts


class POLineIn(BaseModel):
    product_code: str = Field(min_length=1, max_length=80)
    description: str = Field(min_length=1, max_length=500)
    quantity: int = Field(gt=0, le=10_000_000)
    unit_price_paise: int = Field(ge=0, le=10**12)
    tax_rate_bps: int = Field(default=0, ge=0, le=10_000)


class ReceiptLineIn(BaseModel):
    product_code: str = Field(min_length=1, max_length=80)
    quantity_received: int = Field(ge=0, le=10_000_000)
    quantity_rejected: int = Field(default=0, ge=0, le=10_000_000)


def _code(value: str) -> str:
    return value.strip().upper()


def create_purchase_order(session: Session, organization_id: UUID, *, supplier_id: UUID,
                          number: str, order_date, lines: list[POLineIn], actor_id: UUID,
                          notes: str | None = None) -> PurchaseOrder:
    if not session.scalar(select(Supplier.id).where(Supplier.organization_id == organization_id,
                                                    Supplier.id == supplier_id)):
        raise BadRequest("Supplier not found in organization")
    codes = [_code(line.product_code) for line in lines]
    if not lines or len(set(codes)) != len(codes):
        raise BadRequest("Purchase order needs lines with unique product codes")
    if session.scalar(select(PurchaseOrder.id).where(
            PurchaseOrder.organization_id == organization_id,
            PurchaseOrder.number == number.strip())):
        raise Conflict("Purchase order number already exists")
    po = PurchaseOrder(organization_id=organization_id, supplier_id=supplier_id,
                       number=number.strip(), order_date=order_date, notes=notes,
                       created_by=actor_id)
    session.add(po)
    session.flush()
    for line in lines:
        session.add(PurchaseOrderLine(organization_id=organization_id, purchase_order_id=po.id,
                                      product_code=_code(line.product_code),
                                      description=line.description.strip(),
                                      quantity=line.quantity,
                                      unit_price_paise=line.unit_price_paise,
                                      tax_rate_bps=line.tax_rate_bps))
    session.flush()
    audit(session, organization_id, "purchase_order.created", "purchase_order", po.id,
          actor_id=actor_id, after={"number": po.number, "lines": len(lines)})
    return po


def get_po(session: Session, organization_id: UUID, po_id: UUID) -> PurchaseOrder:
    po = session.scalar(select(PurchaseOrder).where(PurchaseOrder.organization_id
                                                    == organization_id,
                                                    PurchaseOrder.id == po_id))
    if po is None:
        raise NotFound("Purchase order not found")
    return po


def po_lines(session: Session, po: PurchaseOrder) -> list[PurchaseOrderLine]:
    return list(session.scalars(select(PurchaseOrderLine).where(
        PurchaseOrderLine.organization_id == po.organization_id,
        PurchaseOrderLine.purchase_order_id == po.id).order_by(PurchaseOrderLine.product_code)))


def record_goods_receipt(session: Session, organization_id: UUID, *, purchase_order_id: UUID,
                         number: str, received_on, lines: list[ReceiptLineIn], actor_id: UUID,
                         document_id: UUID | None = None) -> GoodsReceipt:
    po = get_po(session, organization_id, purchase_order_id)
    if po.status == "cancelled":
        raise Conflict("Purchase order is cancelled")
    known = {line.product_code for line in po_lines(session, po)}
    codes = [_code(line.product_code) for line in lines]
    if not lines or len(set(codes)) != len(codes):
        raise BadRequest("Goods receipt needs lines with unique product codes")
    unknown = [c for c in codes if c not in known]
    if unknown:
        raise BadRequest(f"Products not on the purchase order: {', '.join(unknown)}")
    if any(line.quantity_received + line.quantity_rejected == 0 for line in lines):
        raise BadRequest("Each receipt line needs a received or rejected quantity")
    if session.scalar(select(GoodsReceipt.id).where(GoodsReceipt.organization_id
                                                    == organization_id,
                                                    GoodsReceipt.number == number.strip())):
        raise Conflict("Goods receipt number already exists")
    receipt = GoodsReceipt(organization_id=organization_id, purchase_order_id=po.id,
                           number=number.strip(), received_on=received_on,
                           received_by=actor_id, document_id=document_id)
    session.add(receipt)
    session.flush()
    for line in lines:
        session.add(GoodsReceiptLine(organization_id=organization_id,
                                     goods_receipt_id=receipt.id,
                                     product_code=_code(line.product_code),
                                     quantity_received=line.quantity_received,
                                     quantity_rejected=line.quantity_rejected))
    session.flush()
    audit(session, organization_id, "goods_receipt.recorded", "goods_receipt", receipt.id,
          actor_id=actor_id, after={"purchase_order_id": str(po.id), "number": receipt.number})
    return receipt


def received_quantities(session: Session, po: PurchaseOrder) -> dict[str, int]:
    rows = session.execute(select(GoodsReceiptLine.product_code,
                                  func.sum(GoodsReceiptLine.quantity_received))
                           .join(GoodsReceipt, (GoodsReceipt.id
                                                == GoodsReceiptLine.goods_receipt_id)
                                 & (GoodsReceipt.organization_id
                                    == GoodsReceiptLine.organization_id))
                           .where(GoodsReceipt.organization_id == po.organization_id,
                                  GoodsReceipt.purchase_order_id == po.id)
                           .group_by(GoodsReceiptLine.product_code))
    return {code: int(qty) for code, qty in rows}


def _previously_invoiced(session: Session, po: PurchaseOrder, invoice_id: UUID) -> dict[str, int]:
    """Quantities invoiced by other live invoices already checked against this PO."""
    totals: dict[str, int] = {}
    rows = session.execute(select(ThreeWayMatch.summary).join(
        Invoice, (Invoice.id == ThreeWayMatch.invoice_id)
        & (Invoice.organization_id == ThreeWayMatch.organization_id))
        .where(ThreeWayMatch.organization_id == po.organization_id,
               ThreeWayMatch.purchase_order_id == po.id,
               ThreeWayMatch.superseded_at.is_(None), ThreeWayMatch.invoice_id != invoice_id,
               Invoice.status != "void")).scalars()
    for summary in rows:
        for code, qty in (summary.get("invoiced_quantities") or {}).items():
            totals[code] = totals.get(code, 0) + int(qty)
    return totals


def evaluate(po_rows: list[PurchaseOrderLine], received: dict[str, int],
             previously: dict[str, int], items: list[InvoiceItem], item_codes: dict[UUID, str],
             invoice_total: int, adjustments: int, tolerance_bps: int) -> tuple[list, dict]:
    """Pure comparison; returns (discrepancies, summary)."""
    by_code = {line.product_code: line for line in po_rows}
    by_description = {line.description.strip().upper(): line for line in po_rows}
    discrepancies: list[dict] = []
    invoiced: dict[str, int] = {}
    expected_total = 0

    def flag(code: str, severity: str, product: str | None, expected, actual) -> None:
        discrepancies.append({"code": code, "severity": severity, "product_code": product,
                              "expected": expected, "actual": actual})

    for item in items:
        code = item_codes.get(item.id) or (_code(item.product_code) if item.product_code
                                           else None)
        line = by_code.get(code) if code else by_description.get(item.description.strip()
                                                                 .upper())
        if line is None:
            flag("unknown_product", "blocking", code, None, item.description)
            continue
        code = line.product_code
        invoiced[code] = invoiced.get(code, 0) + item.quantity
        allowed = line.unit_price_paise * tolerance_bps // 10_000
        if abs(item.unit_price_paise - line.unit_price_paise) > allowed:
            flag("unit_price_mismatch", "blocking", code, line.unit_price_paise,
                 item.unit_price_paise)
        if item.tax_rate_bps != line.tax_rate_bps:
            flag("tax_rate_mismatch", "blocking", code, line.tax_rate_bps, item.tax_rate_bps)
        _, line_total = line_amounts(item.quantity, line.unit_price_paise, 0, line.tax_rate_bps)
        expected_total += line_total
    for code, qty in invoiced.items():
        line = by_code[code]
        cumulative = qty + previously.get(code, 0)
        if cumulative > received.get(code, 0):
            flag("quantity_exceeds_received", "blocking", code, received.get(code, 0),
                 cumulative)
        if cumulative > line.quantity:
            flag("quantity_exceeds_ordered", "blocking", code, line.quantity, cumulative)
    for line in po_rows:
        got = received.get(line.product_code, 0)
        if got > line.quantity:
            flag("received_exceeds_ordered", "info", line.product_code, line.quantity, got)
        elif got < line.quantity:
            flag("partial_delivery", "info", line.product_code, line.quantity, got)
    payable = invoice_total + adjustments
    if abs(payable - expected_total) > max(expected_total * tolerance_bps // 10_000, 0):
        # Discounts on the invoice or approved credit notes explain differences; anything
        # else needs a person to look at it.
        flag("total_mismatch", "blocking", None, expected_total, payable)
    summary = {"invoiced_quantities": invoiced, "received_quantities": received,
               "previously_invoiced_quantities": previously,
               "ordered_quantities": {line.product_code: line.quantity for line in po_rows},
               "expected_total_paise": expected_total, "invoice_payable_paise": payable,
               "approved_adjustments_paise": adjustments, "price_tolerance_bps": tolerance_bps,
               "item_product_codes": {str(k): v for k, v in item_codes.items()}}
    return discrepancies, summary


def run_check(session: Session, organization_id: UUID, invoice_id: UUID,
              purchase_order_id: UUID, actor_id: UUID,
              item_product_codes: dict[UUID, str] | None = None) -> ThreeWayMatch:
    invoice = session.scalar(select(Invoice).where(Invoice.organization_id == organization_id,
                                                   Invoice.id == invoice_id).with_for_update())
    if invoice is None or invoice.kind != "payable":
        raise NotFound("Supplier invoice not found")
    if invoice.status == "void":
        raise Conflict("Invoice is void")
    po = get_po(session, organization_id, purchase_order_id)
    if po.supplier_id != invoice.supplier_id:
        raise BadRequest("Purchase order belongs to a different supplier")
    items = list(session.scalars(select(InvoiceItem).where(
        InvoiceItem.organization_id == organization_id, InvoiceItem.invoice_id == invoice.id)
        .order_by(InvoiceItem.position, InvoiceItem.created_at)))
    codes = {k: _code(v) for k, v in (item_product_codes or {}).items()}
    if any(k not in {i.id for i in items} for k in codes):
        raise BadRequest("item_product_codes refers to an item not on this invoice")
    adjustments = int(session.scalar(select(func.coalesce(func.sum(
        FinancialAdjustment.amount_paise), 0)).where(
        FinancialAdjustment.organization_id == organization_id,
        FinancialAdjustment.invoice_id == invoice.id, FinancialAdjustment.status == "approved")))
    discrepancies, summary = evaluate(
        po_lines(session, po), received_quantities(session, po),
        _previously_invoiced(session, po, invoice.id), items, codes, invoice.total_paise,
        adjustments, get_settings().three_way_price_tolerance_bps)
    blocking = any(d["severity"] == "blocking" for d in discrepancies)
    for previous in session.scalars(select(ThreeWayMatch).where(
            ThreeWayMatch.organization_id == organization_id,
            ThreeWayMatch.invoice_id == invoice.id, ThreeWayMatch.superseded_at.is_(None))):
        previous.superseded_at = now()
    session.flush()
    match = ThreeWayMatch(organization_id=organization_id, invoice_id=invoice.id,
                          purchase_order_id=po.id,
                          status="discrepancy" if blocking else "matched",
                          discrepancies=discrepancies, summary=summary, payment_hold=blocking,
                          checked_by=actor_id)
    session.add(match)
    session.flush()
    audit(session, organization_id, "three_way_match.checked", "three_way_match", match.id,
          actor_id=actor_id, after={"invoice_id": str(invoice.id), "status": match.status,
                                    "blocking": sum(1 for d in discrepancies
                                                    if d["severity"] == "blocking")})
    return match


def current_match(session: Session, organization_id: UUID, invoice_id: UUID) -> ThreeWayMatch:
    match = session.scalar(select(ThreeWayMatch).where(
        ThreeWayMatch.organization_id == organization_id, ThreeWayMatch.invoice_id == invoice_id,
        ThreeWayMatch.superseded_at.is_(None)))
    if match is None:
        raise NotFound("No three-way check for this invoice")
    return match


def resolve(session: Session, organization_id: UUID, match_id: UUID, actor_id: UUID,
            note: str) -> ThreeWayMatch:
    """Manual resolution (e.g. accepted short shipment). Lifts the hold; pays nothing."""
    match = session.scalar(select(ThreeWayMatch).where(
        ThreeWayMatch.organization_id == organization_id, ThreeWayMatch.id == match_id)
        .with_for_update())
    if match is None or match.superseded_at is not None:
        raise NotFound("Current three-way check not found")
    if match.status != "discrepancy":
        raise Conflict("Only checks with discrepancies need resolution")
    match.status = "resolved"
    match.payment_hold = False
    match.resolved_by = actor_id
    match.resolved_at = now()
    match.resolution_note = note[:1000]
    audit(session, organization_id, "three_way_match.resolved", "three_way_match", match.id,
          actor_id=actor_id, after={"note": note[:300]})
    return match


def payment_readiness(session: Session, organization_id: UUID, invoice_id: UUID) -> dict:
    """Read-only gate for any future supplier payment approval workflow."""
    match = session.scalar(select(ThreeWayMatch).where(
        ThreeWayMatch.organization_id == organization_id, ThreeWayMatch.invoice_id == invoice_id,
        ThreeWayMatch.superseded_at.is_(None)))
    if match is None:
        return {"invoice_id": str(invoice_id), "ready_for_payment_approval": False,
                "reason": "Three-way verification has not been run"}
    return {"invoice_id": str(invoice_id), "ready_for_payment_approval": not match.payment_hold,
            "reason": None if not match.payment_hold else "Unresolved discrepancies",
            "three_way_match_id": str(match.id), "status": match.status,
            "note": "Approval and execution of payments are separate, manual steps"}
