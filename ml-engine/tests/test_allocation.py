from pathlib import Path

import pandas as pd

from cashbridge_ml.reconciliation.allocation import AllocationPlanner
from cashbridge_ml.reconciliation.hybrid import HybridEngine

MODEL = Path(__file__).resolve().parents[1] / "models/supervised"


def planner(tmp_path, amounts=(4_000_000, 3_500_000, 2_500_000), notices=()):
    invoices = pd.DataFrame([
        ("B1", "C1", f"INV-{index+1:03}", "2025-01-01", "2025-01-31", amount)
        for index, amount in enumerate(amounts)
    ] + [("B2", "C2", "INV-999", "2025-01-01", "2025-01-31", 4_000_000)],
        columns=["business_id", "customer_id", "invoice_id", "invoice_date",
                 "due_date", "invoice_amount_paise"])
    customers = pd.DataFrame([("B1", "C1", "Kaveri Components"),
                              ("B2", "C2", "Kaveri Components")],
                             columns=["business_id", "customer_id", "customer_name"])
    events = pd.DataFrame([
        ("B1", invoice, "2025-01-20", "adjustment_notice", 0, amount, None)
        for invoice, amount in notices],
        columns=["business_id", "invoice_id", "recorded_date", "kind", "cash_paise",
                 "adjustment_paise", "payment_date"])
    engine = HybridEngine(invoices, customers, events, MODEL, tmp_path / "confirmed.sqlite")
    return AllocationPlanner(engine)


def payment(key, amount, narration="NEFT/Kaveri Components INV-001 INV-002"):
    return dict(transaction_id=key, business_id="B1", transaction_date="2025-02-01",
                payment_amount_paise=amount, transaction_description=narration,
                transaction_reference=key)


def test_bundled_payment_uses_two_invoices_and_tenant_scope(tmp_path):
    result = planner(tmp_path).recommend(payment("T1", 7_500_000))
    assert {line["invoice_id"] for line in result["recommended_allocations"]} == {"INV-001", "INV-002"}
    assert sum(line["allocation_amount_paise"] for line in result["recommended_allocations"]) == 7_500_000
    assert result["unallocated_payment_amount_paise"] == 0
    assert result["requires_manual_verification"]


def test_partial_overpayment_and_duplicate(tmp_path):
    service = planner(tmp_path, amounts=(4_000_000,))
    partial = service.recommend(payment("T1", 1_000_000, "IMPS/Kaveri Components INV-001"))
    assert partial["recommended_allocations"][0]["remaining_invoice_balance_paise"] == 3_000_000
    duplicate = service.recommend(payment("T1", 1_000_000))
    assert duplicate["recommendation_status"] == "duplicate transaction"
    excess = service.recommend(payment("T2", 5_000_000, "IMPS/Kaveri Components INV-001"))
    assert excess["unallocated_payment_amount_paise"] == 1_000_000


def test_documented_tds_and_no_invented_adjustment(tmp_path):
    documented = planner(tmp_path, amounts=(1_000_000,), notices=(("INV-001", 20_000),))
    result = documented.recommend(payment("T1", 980_000, "NEFT/Kaveri Components INV-001"))
    line = result["recommended_allocations"][0]
    assert line["documented_adjustment_paise"] == 20_000
    assert line["remaining_invoice_balance_paise"] == 0
    undocumented = planner(tmp_path / "other", amounts=(1_000_000,))
    result = undocumented.recommend(payment("T1", 980_000, "NEFT/Kaveri Components INV-001"))
    assert result["recommended_allocations"][0]["documented_adjustment_paise"] == 0
    assert result["recommended_allocations"][0]["remaining_invoice_balance_paise"] == 20_000


def test_advance_and_alternative_exact_allocations(tmp_path):
    service = planner(tmp_path, amounts=(5_000_000, 2_500_000, 2_500_000))
    result = service.recommend(payment("T1", 5_000_000, "INWARD CREDIT"))
    assert result["alternative_allocations"]
    assert result["recommendation_status"] == "ambiguous match"
    advance = service.recommend(payment("T2", 123_456, "OWN ACCOUNT TRANSFER"))
    assert advance["unallocated_payment_amount_paise"] == 123_456
    assert not advance["recommended_allocations"]
