from pathlib import Path

import pandas as pd
from fastapi.testclient import TestClient

from cashbridge_ml.api.integration import (Context, app, authenticated_context,
                                            reconciliation_engine)
from cashbridge_ml.reconciliation.hybrid import HybridEngine

MODEL = Path(__file__).resolve().parents[1] / "models/supervised"


def engine(tmp_path):
    invoices = pd.DataFrame([("B1", "C1", "INV-1", "2025-01-01", "2025-02-01", 10000)],
                            columns=["business_id", "customer_id", "invoice_id", "invoice_date",
                                     "due_date", "invoice_amount_paise"])
    customers = pd.DataFrame([("B1", "C1", "Kaveri Works")],
                             columns=["business_id", "customer_id", "customer_name"])
    events = pd.DataFrame(columns=["business_id", "invoice_id", "recorded_date", "kind",
                                   "cash_paise", "adjustment_paise", "payment_date"])
    return HybridEngine(invoices, customers, events, MODEL, tmp_path / "confirmation.sqlite")


def transaction(business="B1"):
    return dict(transaction_id="T1", business_id=business, transaction_date="2025-01-20",
                payment_amount_paise=10000, transaction_description="NEFT/Kaveri Works INV-1")


def test_auth_and_business_scope(tmp_path):
    with TestClient(app) as client:
        assert client.get("/api/v1/ml/health").json() == {"status": "ok"}
        assert client.post("/api/v1/ml/reconcile", json=transaction()).status_code == 503
    app.dependency_overrides[authenticated_context] = lambda: Context(business_id="B1")
    shared = engine(tmp_path)
    app.dependency_overrides[reconciliation_engine] = lambda: shared
    try:
        with TestClient(app) as client:
            assert client.post("/api/v1/ml/reconcile", json=transaction("B2")).status_code == 403
            result = client.post("/api/v1/ml/reconcile", json=transaction())
            assert result.status_code == 200
            assert result.json()["suggested_invoice_ids"][0] == "INV-1"
            allocation = client.post("/api/v1/ml/allocate", json=transaction())
            assert allocation.status_code == 200
            assert allocation.json()["recommended_allocations"][0]["invoice_id"] == "INV-1"
            assert client.post("/api/v1/ml/reconcile", json=transaction() | {"payment_amount_paise": -1}).status_code == 422
            assert client.get("/api/v1/ml/model/info").json()["score_calibrated"] is False
    finally:
        app.dependency_overrides.clear()


def test_document_upload_validation(tmp_path):
    app.dependency_overrides[authenticated_context] = lambda: Context(business_id="B1")
    try:
        with TestClient(app) as client:
            bad = dict(document_type="invoice", media_type="application/pdf", contents_base64="YWJj")
            assert client.post("/api/v1/ml/documents/extract", json=bad).status_code == 422
    finally:
        app.dependency_overrides.clear()


def test_document_routes_and_tenant_boundary():
    import base64
    from cashbridge_ml.documents.extract import extract_document

    root = Path(__file__).resolve().parents[1]
    invoice = (root / "data/demo/documents/invoice_clean.pdf").read_bytes()
    parsed = extract_document(invoice, "application/pdf")
    app.dependency_overrides[authenticated_context] = lambda: Context(business_id="B1")
    try:
        with TestClient(app) as client:
            upload = dict(document_type="invoice", media_type="application/pdf",
                          contents_base64=base64.b64encode(invoice).decode())
            response = client.post("/api/v1/ml/documents/extract", json=upload)
            assert response.status_code == 200
            assert response.json()["invoice_number"] == "INV-1024"
            record = dict(document_id="D1", business_id="B1", document_type="invoice",
                          document=parsed.model_dump(mode="json"), sha256="a" * 64)
            duplicate = client.post("/api/v1/ml/documents/duplicates",
                                    json={"new": record | {"document_id": "D2"}, "existing": [record]})
            assert duplicate.status_code == 200
            assert duplicate.json()["potential_matches"]
            blocked = client.post("/api/v1/ml/documents/duplicates",
                                  json={"new": record | {"business_id": "B2"}, "existing": []})
            assert blocked.status_code == 403
            line = {"description": "Steel Bracket", "quantity": "1", "unit_price_paise": 10000}
            document = lambda ref: {"reference": ref, "business_id": "B1", "lines": [line]}
            verified = client.post("/api/v1/ml/documents/verify", json={
                "purchase_order": document("PO-1"), "delivery_receipt": document("GRN-1"),
                "supplier_invoice": document("INV-1")})
            assert verified.status_code == 200
            assert verified.json()["manual_review_required"]
    finally:
        app.dependency_overrides.clear()
