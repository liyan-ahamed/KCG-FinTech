from pathlib import Path

from cashbridge_ml.documents.duplicates import DocumentRecord, find_duplicates
from cashbridge_ml.documents.extract import extract_document, parse_text

SAMPLES = Path(__file__).resolve().parents[1] / "data/demo/documents"


def test_embedded_pdf_field_accuracy_and_math():
    result = extract_document((SAMPLES / "invoice_clean.pdf").read_bytes(), "application/pdf")
    assert result.extraction_method == "embedded_text"
    assert result.invoice_number == "INV-1024"
    assert result.invoice_date.isoformat() == "2025-06-01"
    assert result.gstin == "27ABCDE1234F1Z5"
    assert result.subtotal_paise == 1_000_000
    assert result.total_tax_paise == 180_000
    assert result.total_invoice_amount_paise == 1_180_000
    assert result.product_lines[0].quantity == 10
    assert not result.issues


def test_missing_and_inconsistent_values_are_flagged():
    result = parse_text("Invoice No: ABC\nInvoice Date: 2025-01-20\nDue Date: 2025-01-01\n"
                        "Subtotal: 100.00\nCGST: 9.00\nTotal Tax: 10.00\nGrand Total: 120.00")
    assert result.supplier_name is None
    assert any("Missing" in issue for issue in result.issues)
    assert any("tax" in issue.lower() for issue in result.issues)
    assert any("Due date" in issue for issue in result.issues)
    assert result.field_confidence["supplier_name"] is None


def test_duplicates_are_scoped_and_near_duplicates_recommended():
    original = (SAMPLES / "invoice_clean.pdf").read_bytes()
    changed = (SAMPLES / "invoice_near_duplicate.pdf").read_bytes()
    left = DocumentRecord.from_bytes("D1", "B1", "invoice", extract_document(original, "application/pdf"),
                                     original, 1_180_000)
    same = DocumentRecord.from_bytes("D2", "B1", "invoice", left.document, original)
    near = DocumentRecord.from_bytes("D3", "B1", "invoice", extract_document(changed, "application/pdf"), changed)
    other = DocumentRecord.from_bytes("D4", "B2", "invoice", left.document, original)
    assert find_duplicates(same, [left])["duplicate_status"] == "exact duplicate"
    found = find_duplicates(near, [left, other])
    assert found["duplicate_status"] == "possible duplicate"
    assert [match["document_id"] for match in found["potential_matches"]] == ["D1"]
    assert found["potential_matches"][0]["potential_duplicate_payment_exposure_paise"] == 1_180_000


def test_pretrained_ocr_on_scanned_invoice():
    from cashbridge_ml.documents.extract import PaddleAdapter
    cache = SAMPLES.parents[2] / ".cache/paddlex/official_models"
    if not (cache / "PP-OCRv6_medium_det").exists():
        import pytest
        pytest.skip("Pretrained OCR model cache is not provisioned")
    result = extract_document((SAMPLES / "invoice_scanned.png").read_bytes(), "image/png",
                              ocr=PaddleAdapter())
    assert result.extraction_method == "paddleocr"
    assert result.invoice_number == "INV-2048"
    assert result.total_invoice_amount_paise == 590000
    assert result.field_confidence["invoice_number"] is not None
