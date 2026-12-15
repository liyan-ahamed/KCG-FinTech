from decimal import Decimal

import pytest

from cashbridge_ml.verification.three_way import verify


def request(invoice_quantity="100", received="90", prior="0", billed_price=100000):
    line = lambda quantity, price: dict(description="Steel Bracket", sku="SB-1",
                                        quantity=quantity, unit_price_paise=price)
    return dict(
        purchase_order=dict(reference="PO-71", business_id="B1", lines=[line("100", 100000)]),
        delivery_receipt=dict(reference="GRN-71", business_id="B1", lines=[line(received, None)]),
        supplier_invoice=dict(reference="INV-71", business_id="B1",
                              lines=[line(invoice_quantity, billed_price)],
                              subtotal_paise=int(Decimal(invoice_quantity) * billed_price),
                              tax_paise=0,
                              total_paise=int(Decimal(invoice_quantity) * billed_price)),
        previously_invoiced={"SB-1": prior},
    )


def test_detects_ten_thousand_rupee_quantity_exposure():
    result = verify(request())
    problem = next(item for item in result["discrepancies"] if item["discrepancy_type"] == "excess_quantity")
    assert problem["potential_financial_impact_paise"] == 1_000_000
    assert result["manual_review_required"]


def test_partial_delivery_and_prior_invoice_are_handled():
    clean = verify(request(invoice_quantity="70"))
    assert not any(item["discrepancy_type"] == "excess_quantity" for item in clean["discrepancies"])
    prior = verify(request(invoice_quantity="70", prior="30"))
    assert any(item["discrepancy_type"] == "excess_quantity" for item in prior["discrepancies"])


def test_price_tax_and_business_controls():
    sample = request(invoice_quantity="90", billed_price=110000)
    sample["supplier_invoice"]["total_paise"] += 100
    result = verify(sample)
    kinds = {item["discrepancy_type"] for item in result["discrepancies"]}
    assert {"excess_unit_price", "tax_inconsistent"} <= kinds
    sample["supplier_invoice"]["business_id"] = "B2"
    with pytest.raises(ValueError, match="different businesses"):
        verify(sample)
