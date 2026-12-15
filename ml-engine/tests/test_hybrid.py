from pathlib import Path

import pandas as pd
import pytest

from cashbridge_ml.reconciliation.hybrid import HybridEngine


MODEL = Path(__file__).resolve().parents[1] / "models/supervised"


def fixture(tmp_path):
    invoices = pd.DataFrame([
        ("B1", "C1", "INV-101", "2025-01-01", "2025-01-31", 10000),
        ("B1", "C2", "INV-102", "2025-01-01", "2025-01-31", 10000),
        ("B2", "C3", "INV-201", "2025-01-01", "2025-01-31", 10000)],
        columns=["business_id", "customer_id", "invoice_id", "invoice_date",
                 "due_date", "invoice_amount_paise"])
    customers = pd.DataFrame([
        ("B1", "C1", "Kaveri Components"), ("B1", "C2", "Kaveri Components"),
        ("B2", "C3", "Kaveri Components")],
        columns=["business_id", "customer_id", "customer_name"])
    events = pd.DataFrame(columns=[
        "business_id", "invoice_id", "recorded_date", "kind", "cash_paise",
        "adjustment_paise", "payment_date"])
    return HybridEngine(invoices, customers, events, MODEL, tmp_path / "confirmed.sqlite")


def transaction(key="T1", **changes):
    record = dict(transaction_id=key, business_id="B1", transaction_date="2025-02-01",
                payment_amount_paise=10000, transaction_description="NEFT/INWARD CREDIT",
                transaction_reference=key)
    return record | changes


def test_identical_amounts_missing_reference_and_manual_correction(tmp_path):
    engine = fixture(tmp_path)
    result = engine.recommend(transaction())
    assert result["recommendation_status"] in {"ambiguous match", "unmatched transaction"}
    assert len(result["suggested_invoice_ids"]) <= 3
    with pytest.raises(ValueError, match="another business"):
        engine.confirm(dict(transaction_id="T1", business_id="B1", accountant_id="accountant",
                            allocations=[dict(invoice_id="INV-201", amount_paise=10000)]))
    confirmed = engine.confirm(dict(transaction_id="T1", business_id="B1", accountant_id="accountant",
                                    allocations=[dict(invoice_id="INV-102", amount_paise=10000)]))
    assert confirmed["status"] == "confirmed"
    assert engine.recommend(transaction())["recommendation_status"] == "previously reconciled payment"
    with pytest.raises(ValueError, match="already confirmed"):
        engine.confirm(dict(transaction_id="T1", business_id="B1", accountant_id="accountant",
                            allocations=[dict(invoice_id="INV-102", amount_paise=10000)]))


def test_partial_unknown_customer_and_duplicate(tmp_path):
    engine = fixture(tmp_path)
    first = engine.recommend(transaction(payment_amount_paise=4000,
                                         transaction_description="IMPS/Kaveri C INV-101"))
    assert first["candidates"][0]["proposed_allocation_amount_paise"] == 4000
    duplicate = engine.recommend(transaction(key="T2", payment_amount_paise=4000,
                                             transaction_description="IMPS/UNKNOWN",
                                             transaction_reference="T1"))
    assert duplicate["recommendation_status"] == "duplicate transaction"
    with pytest.raises(ValueError, match="exceed"):
        engine.confirm(dict(transaction_id="T1", business_id="B1", accountant_id="accountant",
                            allocations=[dict(invoice_id="INV-101", amount_paise=4001)]))


def test_low_confidence_validation_and_no_balance_mutation(tmp_path):
    engine = fixture(tmp_path)
    with pytest.raises(ValueError):
        engine.recommend(transaction(payment_amount_paise=-1))
    original = engine.pipeline.tenants["B1"].open
    result = engine.recommend(transaction(transaction_description=None, payment_amount_paise=123))
    assert result["recommendation_status"] in {"unmatched transaction", "ambiguous match"}
    assert all(item["matching_score"] is None or 0 <= item["matching_score"] <= 1
               for item in result["candidates"])
    assert original["INV-101"].balance == 10000
    with pytest.raises(ValueError, match="before confirmation"):
        engine.confirm(dict(transaction_id="OTHER", business_id="B1", accountant_id="a",
                            allocations=[dict(invoice_id="INV-101", amount_paise=1)]))
