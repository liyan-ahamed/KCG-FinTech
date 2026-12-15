"""The real ML package (ml-engine/) loaded through the backend's own entrypoint loader and
validators. Skipped when `cashbridge_ml` is not installed (`pip install -e ../ml-engine`)."""

from datetime import UTC, date, datetime
from pathlib import Path
from uuid import uuid4

import pytest

from app.core.config import get_settings
from app.integrations import duplicates, ml_matching, ocr, teammate
from app.integrations.matching import (
    CandidateInvoice,
    CustomerFeatures,
    IncomingTransaction,
    MatchInput,
)

pytest.importorskip("cashbridge_ml.backend_adapters")
pytest.importorskip("xgboost")

ADAPTERS = "cashbridge_ml.backend_adapters"
SAMPLE = Path(__file__).resolve().parents[2] / "ml-engine/data/demo/documents/invoice_clean.pdf"


@pytest.fixture(autouse=True)
def real_engine(monkeypatch):
    monkeypatch.setenv("RECONCILIATION_MODEL_ENTRYPOINT", f"{ADAPTERS}:build_matcher")
    monkeypatch.delenv("RECONCILIATION_MODEL_PATH", raising=False)
    monkeypatch.setenv("DUPLICATE_DETECTOR_ENTRYPOINT", f"{ADAPTERS}:build_duplicate_detector")
    monkeypatch.setenv("DOCUMENT_EXTRACTOR_ENTRYPOINT", f"{ADAPTERS}:build_document_extractor")
    get_settings.cache_clear()
    teammate.reset_cache()
    yield
    get_settings.cache_clear()
    teammate.reset_cache()


def test_reconciliation_uses_trained_model_and_passes_backend_validation():
    org, kaveri, lotus = uuid4(), uuid4(), uuid4()
    target, other = uuid4(), uuid4()
    data = MatchInput(
        transaction=IncomingTransaction(id=uuid4(), organization_id=org,
                                        booked_at=datetime(2026, 12, 10, tzinfo=UTC),
                                        amount_paise=150_000,
                                        description="NEFT KAVERI WORKS INV-2026-014"),
        candidates=[CandidateInvoice(id=target, customer_id=kaveri, number="INV-2026-014",
                                     outstanding_paise=150_000, issue_date=date(2026, 11, 1),
                                     due_date=datetime(2026, 12, 1, tzinfo=UTC)),
                    CandidateInvoice(id=other, customer_id=lotus, number="INV-2026-016",
                                     outstanding_paise=150_000, issue_date=date(2026, 11, 5),
                                     due_date=datetime(2026, 12, 5, tzinfo=UTC))],
        customers=[CustomerFeatures(id=kaveri, name="Kaveri Works"),
                   CustomerFeatures(id=lotus, name="Blue Lotus Retail")])
    status = ml_matching.model_status()
    assert status["available"], status["reason"]
    outcome = ml_matching.recommend(data)
    assert outcome.engine == "ml" and outcome.fallback_reason is None
    assert outcome.scores_calibrated is False
    assert outcome.result.requires_manual_review is True
    assert outcome.result.candidates[0].invoice_ids == [target]


def test_duplicate_detection_uses_ml_engine():
    party = uuid4()
    existing = duplicates.InvoiceDocument(id=uuid4(), number="INV-77", counterparty_id=party,
                                          counterparty_name="Kaveri Works", total_paise=500_000,
                                          issue_date=date(2026, 12, 1))
    target = duplicates.InvoiceDocument(number="inv 77", counterparty_id=party,
                                        counterparty_name="Kaveri Works", total_paise=500_000,
                                        issue_date=date(2026, 12, 1))
    result = duplicates.detect(target, [existing])
    assert result.engine == "teammate" and result.fallback_reason is None
    assert [w.invoice_id for w in result.warnings] == [existing.id]


@pytest.mark.skipif(not SAMPLE.exists(), reason="ml-engine demo documents not present")
def test_document_extraction_uses_ml_engine():
    pytest.importorskip("pypdf")
    output = ocr.extract(SAMPLE.read_bytes(), "application/pdf", "invoice")
    assert output.available and output.error is None, output.error
    assert output.fields["invoice_number"]
