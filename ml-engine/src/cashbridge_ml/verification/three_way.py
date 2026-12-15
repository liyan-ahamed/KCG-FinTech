"""Conventional purchase-order, receipt and invoice comparisons."""
from decimal import Decimal
from uuid import uuid4

from pydantic import BaseModel, Field
from rapidfuzz import fuzz


class LineItem(BaseModel):
    description: str
    quantity: Decimal = Field(ge=0)
    unit_price_paise: int | None = Field(default=None, ge=0)
    sku: str | None = None
    tax_paise: int | None = Field(default=None, ge=0)


class TradeDocument(BaseModel):
    reference: str
    business_id: str
    lines: list[LineItem]
    subtotal_paise: int | None = Field(default=None, ge=0)
    tax_paise: int | None = Field(default=None, ge=0)
    total_paise: int | None = Field(default=None, ge=0)


class VerificationInput(BaseModel):
    purchase_order: TradeDocument
    delivery_receipt: TradeDocument
    supplier_invoice: TradeDocument
    previously_invoiced: dict[str, Decimal] = Field(default_factory=dict)
    quantity_tolerance: Decimal = Decimal("0")
    price_tolerance_paise: int = 0


def normalize(text):
    return " ".join("".join(char if char.isalnum() else " " for char in text.casefold()).split())


def line_match(item, candidates, used, threshold=.82):
    if item.sku:
        found = [(index, 1.0) for index, other in enumerate(candidates)
                 if index not in used and other.sku and other.sku.casefold() == item.sku.casefold()]
        if found:
            return found[0]
    scored = [(index, fuzz.ratio(normalize(item.description), normalize(other.description)) / 100)
              for index, other in enumerate(candidates) if index not in used]
    selected = max(scored, key=lambda item: item[1], default=None)
    return selected if selected and selected[1] >= threshold else None


def verify(request: VerificationInput | dict) -> dict:
    request = VerificationInput.model_validate(request)
    po, receipt, invoice = (request.purchase_order, request.delivery_receipt,
                            request.supplier_invoice)
    if len({po.business_id, receipt.business_id, invoice.business_id}) != 1:
        raise ValueError("Documents belong to different businesses")
    discrepancies, matched, used_po, used_receipt = [], [], set(), set()

    def issue(kind, description, expected, actual, impact=0, severity="review"):
        discrepancies.append(dict(discrepancy_type=kind, product=description,
                                  expected_value=str(expected), actual_value=str(actual),
                                  potential_financial_impact_paise=max(0, int(impact)),
                                  severity=severity, recommended_action="Accountant review"))

    for item in invoice.lines:
        po_match = line_match(item, po.lines, used_po)
        receipt_match = line_match(item, receipt.lines, used_receipt)
        if not po_match:
            issue("unexpected_product", item.description, "on purchase order", "absent",
                  (item.unit_price_paise or 0) * item.quantity, "high")
            continue
        po_index, po_similarity = po_match
        used_po.add(po_index)
        ordered = po.lines[po_index]
        if not receipt_match:
            issue("missing_delivery", item.description, "received item", "absent",
                  (item.unit_price_paise or 0) * item.quantity, "high")
            continue
        receipt_index, receipt_similarity = receipt_match
        used_receipt.add(receipt_index)
        delivered = receipt.lines[receipt_index]
        prior = request.previously_invoiced.get(item.sku or normalize(item.description), Decimal(0))
        if prior < 0:
            raise ValueError("Previously invoiced quantity must be nonnegative")
        available = max(Decimal(0), min(ordered.quantity, delivered.quantity) - prior)
        if item.quantity > available + request.quantity_tolerance:
            impact = (item.quantity - available) * (item.unit_price_paise or ordered.unit_price_paise or 0)
            issue("excess_quantity", item.description, available, item.quantity, impact, "high")
        if ordered.unit_price_paise is not None and item.unit_price_paise is not None:
            if item.unit_price_paise > ordered.unit_price_paise + request.price_tolerance_paise:
                impact = item.quantity * (item.unit_price_paise - ordered.unit_price_paise)
                issue("excess_unit_price", item.description, ordered.unit_price_paise,
                      item.unit_price_paise, impact, "high")
        if min(po_similarity, receipt_similarity) < .9:
            issue("uncertain_item_match", item.description, "clear product identity",
                  "fuzzy description match")
        matched.append(dict(invoice_product=item.description,
                            purchase_order_product=ordered.description,
                            delivery_product=delivered.description,
                            ordered_quantity=str(ordered.quantity), received_quantity=str(delivered.quantity),
                            previously_invoiced_quantity=str(prior), invoiced_quantity=str(item.quantity),
                            agreed_unit_price_paise=ordered.unit_price_paise,
                            billed_unit_price_paise=item.unit_price_paise))
    for index, item in enumerate(po.lines):
        if index not in used_po:
            issue("missing_in_invoice", item.description, "ordered item", "not billed", 0, "info")
    for index, item in enumerate(receipt.lines):
        if index not in used_receipt:
            issue("unmatched_receipt_item", item.description, "ordered item", "not billed", 0, "info")
    normalized = [item.sku.casefold() if item.sku else normalize(item.description)
                  for item in invoice.lines]
    if len(normalized) != len(set(normalized)):
        issue("duplicate_line_item", "invoice", "unique lines", "repeated item", 0, "high")
    if invoice.subtotal_paise is not None and all(item.unit_price_paise is not None for item in invoice.lines):
        calculated = sum(item.quantity * item.unit_price_paise for item in invoice.lines)
        if calculated != invoice.subtotal_paise:
            issue("subtotal_inconsistent", "invoice", calculated, invoice.subtotal_paise,
                  abs(calculated - invoice.subtotal_paise), "high")
    if invoice.tax_paise is not None and invoice.subtotal_paise is not None and invoice.total_paise is not None:
        if invoice.subtotal_paise + invoice.tax_paise != invoice.total_paise:
            issue("tax_inconsistent", "invoice", invoice.subtotal_paise + invoice.tax_paise,
                  invoice.total_paise, abs(invoice.subtotal_paise + invoice.tax_paise - invoice.total_paise), "high")
    return dict(verification_id=str(uuid4()), business_id=po.business_id,
                document_references=dict(purchase_order=po.reference,
                                         delivery_receipt=receipt.reference,
                                         supplier_invoice=invoice.reference),
                matched_line_items=matched, discrepancies=discrepancies,
                verification_status="manual review required" if discrepancies else "ready for accountant review",
                recommended_action="Accountant verification before payment",
                manual_review_required=True)
