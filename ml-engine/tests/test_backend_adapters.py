"""The backend loads these factories by entrypoint; check their output against its contract."""
from datetime import date, datetime, timezone
from pathlib import Path
from uuid import uuid4

from cashbridge_ml.backend_adapters import (build_document_extractor, build_duplicate_detector,
                                            build_matcher)

SAMPLES = Path(__file__).resolve().parents[1] / "data/demo/documents"


def match_input(amount=150_000, description="NEFT KAVERI WORKS INV-2026-014"):
    kaveri, lotus = str(uuid4()), str(uuid4())
    first, second, third = str(uuid4()), str(uuid4()), str(uuid4())
    return dict(
        transaction=dict(id=str(uuid4()), organization_id=str(uuid4()),
                         booked_at=datetime(2026, 12, 10, tzinfo=timezone.utc),
                         amount_paise=amount, description=description, payer_name=None),
        candidates=[
            dict(id=first, customer_id=kaveri, number="INV-2026-014", outstanding_paise=150_000,
                 due_date=datetime(2026, 12, 1), issue_date=date(2026, 11, 1)),
            dict(id=second, customer_id=kaveri, number="INV-2026-015", outstanding_paise=50_000,
                 due_date=datetime(2026, 12, 20), issue_date=date(2026, 11, 20)),
            dict(id=third, customer_id=lotus, number="INV-2026-016", outstanding_paise=150_000,
                 due_date=datetime(2026, 12, 5), issue_date=date(2026, 11, 5)),
        ],
        customers=[dict(id=kaveri, name="Kaveri Works"), dict(id=lotus, name="Blue Lotus Retail")],
        history=[dict(customer_id=kaveri, amount_paise=90_000)],
    ), (first, second, third)


def check_contract(result, offered, amount):
    assert result["requires_manual_review"] is True
    assert result["scores_calibrated"] is False
    assert result["model_version"]
    assert result["candidates"] or result["no_match"]
    for candidate in result["candidates"]:
        assert 0 <= candidate["score"] <= 1
        assert set(candidate["invoice_ids"]) <= set(offered)
        assert sorted(a["invoice_id"] for a in candidate["allocations"]) == sorted(
            candidate["invoice_ids"])
        assert sum(a["amount_paise"] for a in candidate["allocations"]) <= amount
        assert all(isinstance(v, (str, int, float, bool)) for v in candidate["factors"].values())


def test_matcher_ranks_referenced_invoice_first():
    data, (first, _, _) = match_input()
    result = build_matcher().recommend(data)
    check_contract(result, [c["id"] for c in data["candidates"]], 150_000)
    assert result["candidates"][0]["invoice_ids"] == [first]
    assert "reference" in result["candidates"][0]["factors"]


def test_matcher_proposes_same_customer_bundle():
    data, (first, second, _) = match_input(amount=200_000, description="NEFT KAVERI WORKS")
    result = build_matcher().recommend(data)
    check_contract(result, [c["id"] for c in data["candidates"]], 200_000)
    bundles = [c for c in result["candidates"] if len(c["invoice_ids"]) > 1]
    assert any(sorted(c["invoice_ids"]) == sorted([first, second]) for c in bundles)


def test_matcher_reports_no_match_without_candidates():
    data, _ = match_input()
    data["candidates"] = []
    result = build_matcher().recommend(data)
    assert result["candidates"] == [] and result["no_match"] is True


def test_duplicate_detector_contract():
    detector = build_duplicate_detector()
    party = str(uuid4())
    original = dict(id=str(uuid4()), number="INV-77", counterparty_id=party,
                    counterparty_name="Kaveri Works", total_paise=500_000,
                    issue_date=date(2026, 12, 1), text="Steel rods")
    unrelated = dict(id=str(uuid4()), number="INV-12", counterparty_id=str(uuid4()),
                     counterparty_name="Blue Lotus", total_paise=1_000,
                     issue_date=date(2026, 1, 1), text="Paper")
    target = dict(original, id=None, number="inv 77")
    warnings = detector.detect(target, [original, unrelated])
    assert [w["invoice_id"] for w in warnings] == [original["id"]]
    assert 0 <= warnings[0]["score"] <= 1 and detector.version


def test_document_extractor_contract():
    extractor = build_document_extractor()
    content = (SAMPLES / "invoice_clean.pdf").read_bytes()
    output = extractor.extract(content, "application/pdf", "invoice")
    assert isinstance(output["fields"], dict) and isinstance(output["confidence"], dict)
    assert output["fields"]["invoice_number"]
    assert extractor.name and extractor.version
