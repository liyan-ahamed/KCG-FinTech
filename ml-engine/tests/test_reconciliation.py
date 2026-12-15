import math

import pandas as pd
import pytest

from cashbridge_ml.reconciliation.candidates import CandidatePipeline
from cashbridge_ml.reconciliation.features import FEATURE_COLUMNS, NameCorpus, description_parts, name_score


def frames():
    customers = pd.DataFrame([
        ("A", "1", "Kaveri Machine Works", "0007"), ("A", "2", "Kaveri Machine Tools", "0008"),
        ("B", "1", "Kaveri Machine Works", "0007")],
        columns=["business_id", "customer_id", "customer_name", "payer_identifier"])
    invoices = pd.DataFrame([
        ("A", "1", "INV-101", "2025-01-01", "2025-01-15", 10000, 0),
        ("A", "2", "INV-102", "2025-01-01", "2025-01-20", 10000, 450),
        ("B", "1", "INV-101", "2025-01-01", "2025-01-15", 10000, 0),
        ("A", "1", "INV-104", "2025-02-01", None, 10000, 10000)],
        columns=["business_id", "customer_id", "invoice_id", "invoice_date",
                 "due_date", "invoice_amount_paise", "outstanding_amount_paise"])
    events = pd.DataFrame([
        ("A", "INV-101", "2025-01-04", "verified_posting", 4000, 0, "2025-01-03"),
        ("A", "INV-101", "2025-01-07", "adjustment_notice", 0, 500, None),
        ("A", "INV-101", "2025-01-12", "verified_posting", 5500, 500, "2025-01-12")],
        columns=["business_id", "invoice_id", "recorded_date", "kind", "cash_paise",
                 "adjustment_paise", "payment_date"])
    return invoices, customers, events


def tx(day, **overrides):
    return {"transaction_id": "T1", "business_id": "A", "transaction_date": day,
            "payment_amount_paise": 5500, "transaction_description": "NEFT/Kaveri M W INV-101",
            "payer_identifier": "0007", **overrides}


def test_text_and_tfidf():
    assert description_parts(" Cr: NEFT / KAVERI—Works / INV 101, inv-1029") == (
        "kaveri works", ("inv101", "inv1029"))
    assert description_parts(pd.NA) == ("", ())
    assert name_score("kaveri m w", "kaveri machine works") == 1
    corpus = NameCorpus(["kaveri works", "kaveri tools", "neel"])
    sims = corpus.similarities("kaveri works")
    assert sims["kaveri works"] == pytest.approx(1)
    assert 0 < sims["kaveri tools"] < sims["kaveri works"]
    assert sims["neel"] == 0


def test_chronology_balance_adjustments_history_and_closure():
    pipeline = CandidatePipeline(*frames())
    before, pool = pipeline.for_transaction(tx("2025-01-04"))
    assert pool == 2
    first, other = before
    assert first["amount_difference_paise"] == 4500
    assert first["verified_line_count"] == 0 and math.isnan(first["mean_verified_cash_paise"])
    assert first["exact_reference"] == first["known_payer_match"] == 1
    assert other["known_payer_match"] == 0 and other["exact_reference"] == 0
    rows, _ = pipeline.for_transaction(tx("2025-01-07"))
    assert math.isnan(rows[0]["documented_adjustment_match"])
    rows, _ = pipeline.for_transaction(tx("2025-01-08"))
    first = rows[0]
    assert first["amount_difference_paise"] == 500
    assert first["relative_amount_difference"] == pytest.approx(500 / 6000)
    assert first["payment_balance_ratio"] == pytest.approx(5500 / 6000)
    assert first["exact_amount"] == 0 and first["documented_adjustment_match"] == 1
    assert first["invoice_age_days"] == 7 and first["days_from_due"] == -7
    assert first["verified_line_count"] == 1 and first["mean_verified_invoice_age_days"] == 2
    assert first["mean_verified_cash_paise"] == 4000
    assert pipeline.for_transaction(tx("2025-01-12"))[1] == 2
    rows, pool = pipeline.for_transaction(tx("2025-01-13"))
    assert pool == 1 and rows[0]["invoice_id"] == "INV-102"
    with pytest.raises(ValueError, match="date order"):
        pipeline.for_transaction(tx("2025-01-09"))


def test_unknowns_and_partial_reference():
    pipe = CandidatePipeline(*frames())
    rows, _ = pipe.for_transaction(tx("2025-02-02", payment_amount_paise=None,
                                      transaction_description=None, payer_identifier=None))
    row = next(r for r in rows if r["invoice_id"] == "INV-104")
    for field in ("name_similarity", "name_tfidf_cosine", "relative_amount_difference", "exact_amount",
                  "days_from_due", "exact_reference", "known_payer_match", "documented_adjustment_match"):
        assert math.isnan(row[field])
    rows, _ = pipe.for_transaction(tx("2025-02-03", transaction_description="INV-1029"))
    bad = next(r for r in rows if r["invoice_id"] == "INV-102")
    assert bad["exact_reference"] == 0 and 0 < bad["reference_similarity"] < 1


def test_future_other_business_and_closing_balances_cannot_change_features():
    invoices, customers, events = frames()
    request = tx("2025-01-05")
    full, _ = CandidatePipeline(invoices, customers, events).for_transaction(request)
    invoices = invoices.query("business_id == 'A' and invoice_date <= '2025-01-05'").copy()
    invoices["outstanding_amount_paise"] = 999999
    restricted, _ = CandidatePipeline(invoices, customers.query("business_id == 'A'"),
                                      events.iloc[:1]).for_transaction(request)
    pd.testing.assert_frame_equal(pd.DataFrame(full), pd.DataFrame(restricted))
    assert set(full[0]) == {"business_id", "transaction_id", "invoice_id", *FEATURE_COLUMNS}


def test_all_equal_amount_negatives_survive_blocking():
    invoices, customers, events = frames()
    many = pd.concat([invoices.iloc[[0]].assign(invoice_id=f"INV-{i}") for i in range(40)])
    rows, pool = CandidatePipeline(many, customers, events.iloc[:0]).for_transaction(
        tx("2025-01-05", payment_amount_paise=10000, transaction_description="INWARD CREDIT"))
    assert len(rows) == pool == 40
    assert all(r["exact_amount"] == 1 for r in rows)


def test_export_labels_retrieved_edges_and_keeps_empty_requests(tmp_path):
    from cashbridge_ml.reconciliation.__main__ import run

    invoices, customers, events = frames()
    invoices = invoices.query("business_id == 'A'").copy()
    requests = [
        tx("2024-12-20", transaction_id="before"),
        tx("2025-01-03", transaction_id="bundle", payment_amount_paise=20000),
        tx("2025-01-03", transaction_id="unrelated"),
    ]
    tables = dict(invoices=invoices, customers=customers, operational_events=events,
                  bank_transactions=pd.DataFrame(requests),
                  payment_allocations=pd.DataFrame([("bundle", "INV-101"), ("bundle", "INV-102")],
                                                   columns=["transaction_id", "invoice_id"]))
    for name, frame in tables.items():
        frame.to_csv(tmp_path / f"{name}.csv", index=False)
    out = tmp_path / "out"
    run(tmp_path, out)
    pairs = pd.read_csv(out / "candidate_pairs.csv.gz")
    assert pairs.groupby("transaction_id").label.sum().to_dict() == {"bundle": 2, "unrelated": 0}
    audit = pd.read_csv(out / "retrieval_evaluation.csv").set_index("transaction_id")
    assert audit.loc["before", "candidate_count"] == 0 and audit.loc["bundle", "true_invoice_count"] == 2
    # Changing all labels leaves candidates and every prediction-time feature intact.
    tables["payment_allocations"].iloc[:0].to_csv(tmp_path / "payment_allocations.csv", index=False)
    run(tmp_path, tmp_path / "unlabelled")
    changed = pd.read_csv(tmp_path / "unlabelled/candidate_pairs.csv.gz")
    pd.testing.assert_frame_equal(pairs.drop(columns="label"), changed.drop(columns="label"))
    assert not changed.label.any()
