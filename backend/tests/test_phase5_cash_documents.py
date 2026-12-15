"""Cash, cheques and deposits; document extraction; duplicate invoices; three-way matching.
Fictional data only."""

import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.integrations import teammate
from app.models import (
    AuditLog,
    BankTransaction,
    CashLedgerEntry,
    DocumentBlob,
    FinancialAdjustment,
    Invoice,
    InvoiceItem,
    Payment,
    PaymentReceipt,
    Supplier,
)
from app.services.common import business_today
from tests.phase5_support import balance, day, import_rows, org_url

PDF = b"%PDF-1.4 fictional supplier invoice"


@pytest.fixture(autouse=True)
def no_teammate(monkeypatch):
    for name in ("RECONCILIATION_MODEL_ENTRYPOINT", "DUPLICATE_DETECTOR_ENTRYPOINT",
                 "DOCUMENT_EXTRACTOR_ENTRYPOINT", "DOCUMENT_STORAGE_BACKEND"):
        monkeypatch.delenv(name, raising=False)
    get_settings.cache_clear()
    teammate.reset_cache()
    yield
    teammate.reset_cache()


def today() -> str:
    return business_today().isoformat()


def record_cash(client, world, role="staff", amount=40_000, voucher="CV-0001",
                received_by="staff", allocations=None):
    allocations = allocations if allocations is not None else [
        {"invoice_id": str(world.invoice_id), "amount_paise": amount}]
    return client.post(org_url(world, "/cash-payments"), headers=world.auth(role), json={
        "customer_id": str(world.customer_id), "amount_paise": amount, "received_on": today(),
        "received_by": str(world.users[received_by]), "voucher_number": voucher,
        "allocations": allocations})


# -- cash -------------------------------------------------------------------------------------

def test_cash_record_approve_receipt_ledger_and_audit(client, session, world):
    recorded = record_cash(client, world)
    assert recorded.status_code == 201, recorded.text
    payment = recorded.json()
    assert payment["status"] == "pending"
    assert balance(client, world, world.invoice_id) == 100_000  # pending cash: no effect
    assert record_cash(client, world, voucher="cv 0001").status_code == 409  # same voucher
    url = org_url(world, f"/cash-payments/{payment['id']}/approve")
    assert client.post(url, headers=world.auth("staff")).status_code == 403
    approved = client.post(url, headers=world.auth("accountant"))
    assert approved.status_code == 200, approved.text
    body = approved.json()
    assert body["payment"]["status"] == "confirmed"
    assert body["receipt"]["receipt_number"].startswith("RCPT-")
    assert body["receipt"]["snapshot"]["allocations"][0]["amount_paise"] == 40_000
    assert balance(client, world, world.invoice_id) == 60_000
    assert client.post(url, headers=world.auth("accountant")).status_code == 409  # once only
    position = client.get(org_url(world, "/cash/position"), headers=world.auth("staff")).json()
    assert position["cash_on_hand_paise"] == 40_000
    ledger = session.scalars(select(CashLedgerEntry).where(
        CashLedgerEntry.organization_id == world.org_id)).all()
    assert [(e.source_type, e.amount_paise) for e in ledger] == [("cash_payment", 40_000)]
    assert str(ledger[0].source_id) == payment["id"]
    actions = set(session.scalars(select(AuditLog.action).where(
        AuditLog.entity_id == payment["id"])))
    assert {"cash_payment.recorded", "cash_payment.approved"} <= actions
    out = client.get(org_url(world, f"/payments/{payment['id']}"),
                     headers=world.auth("accountant")).json()
    assert out["counts_as_bank_cash"] is False and out["counts_as_physical_cash"] is True


def test_cash_segregation_of_duties(client, world):
    by_accountant = record_cash(client, world, role="accountant", received_by="accountant",
                                voucher="CV-0002").json()
    self_approve = client.post(org_url(world, f"/cash-payments/{by_accountant['id']}/approve"),
                               headers=world.auth("accountant"))
    assert self_approve.status_code == 403
    assert client.post(org_url(world, f"/cash-payments/{by_accountant['id']}/approve"),
                       headers=world.auth("admin")).status_code == 200


def test_cash_validation_rejection_and_reversal(client, session, world):
    assert record_cash(client, world, amount=200_000).status_code == 400  # > invoice balance
    over_plan = record_cash(client, world, amount=10, voucher="CV-0003",
                            allocations=[{"invoice_id": str(world.invoice_id),
                                          "amount_paise": 20}])
    assert over_plan.status_code == 400
    pending = record_cash(client, world, voucher="CV-0004").json()
    rejected = client.post(org_url(world, f"/cash-payments/{pending['id']}/reject"),
                           json={"reason": "Counted short"}, headers=world.auth("accountant"))
    assert rejected.json()["status"] == "cancelled"
    approved = record_cash(client, world, voucher="CV-0005").json()
    client.post(org_url(world, f"/cash-payments/{approved['id']}/approve"),
                headers=world.auth("accountant"))
    url = org_url(world, f"/cash-payments/{approved['id']}/reverse")
    assert client.post(url, json={"reason": "Counterfeit note"},
                       headers=world.auth("accountant")).status_code == 403
    reversed_ = client.post(url, json={"reason": "Counterfeit note"},
                            headers=world.auth("owner"))
    assert reversed_.status_code == 200 and reversed_.json()["status"] == "cancelled"
    assert balance(client, world, world.invoice_id) == 100_000
    assert client.get(org_url(world, "/cash/position"),
                      headers=world.auth("staff")).json()["cash_on_hand_paise"] == 0


def test_cash_deposit_is_internal_transfer_not_income(client, session, world):
    cash = record_cash(client, world, amount=30_000, voucher="CV-0010").json()
    client.post(org_url(world, f"/cash-payments/{cash['id']}/approve"),
                headers=world.auth("accountant"))
    too_much = client.post(org_url(world, "/cash-deposits"), headers=world.auth("accountant"),
                           json={"amount_paise": 30_001, "deposited_on": today(),
                                 "reference": "SLIP-1"})
    assert too_much.status_code == 409
    deposit = client.post(org_url(world, "/cash-deposits"), headers=world.auth("accountant"),
                          json={"amount_paise": 30_000, "deposited_on": today(),
                                "reference": "SLIP-1", "account_identifier": "ACC-0001"})
    assert deposit.status_code == 201, deposit.text
    position = client.get(org_url(world, "/cash/position"), headers=world.auth("staff")).json()
    assert position["cash_on_hand_paise"] == 0
    assert position["deposits_in_transit_paise"] == 30_000
    txn = import_rows(client, world, [(day(0), "BY CASH DEPOSIT SLIP 1", "SLIP1", "",
                                       "300.00", "")])[0]
    assert txn["classification"] == "cash_deposit"
    blocked = client.post(org_url(world, f"/bank-transactions/{txn['id']}/recommendations"),
                          headers=world.auth("accountant"))
    assert blocked.status_code == 409  # never matched to invoices as new income
    matched = client.post(org_url(world, f"/cash-deposits/{deposit.json()['id']}/match"),
                          json={"bank_transaction_id": txn["id"]},
                          headers=world.auth("accountant"))
    assert matched.status_code == 200 and matched.json()["status"] == "matched"
    assert session.scalar(select(Payment).where(Payment.bank_transaction_id == txn["id"])) \
        is None
    row = session.get(BankTransaction, txn["id"])
    session.refresh(row)
    assert row.status == "confirmed"
    position = client.get(org_url(world, "/cash/position"), headers=world.auth("staff")).json()
    assert position["deposits_in_transit_paise"] == 0
    assert balance(client, world, world.invoice_id) == 70_000  # only the cash payment counted
    duplicate = client.post(org_url(world, "/cash-deposits"), headers=world.auth("accountant"),
                            json={"amount_paise": 1, "deposited_on": today(),
                                  "reference": "slip-1"})
    assert duplicate.status_code == 409


# -- cheques ----------------------------------------------------------------------------------

def record_cheque(client, world, number="000123", amount=50_000, invoice_id=None):
    return client.post(org_url(world, "/cheque-payments"), headers=world.auth("staff"), json={
        "customer_id": str(world.customer_id), "amount_paise": amount, "cheque_number": number,
        "bank_name": "Fictional Co-op Bank", "cheque_date": today(), "received_on": today(),
        "received_by": str(world.users["staff"]),
        "allocations": [{"invoice_id": str(invoice_id or world.second_invoice_id),
                         "amount_paise": amount}]})


def test_cheque_pending_until_cleared_against_bank(client, session, world):
    cheque = record_cheque(client, world)
    assert cheque.status_code == 201, cheque.text
    assert cheque.json()["status"] == "pending"
    assert record_cheque(client, world).status_code == 409  # same cheque twice
    assert balance(client, world, world.second_invoice_id) == 50_000
    wrong = import_rows(client, world, [(day(0), "CLG CHQ 000123 BLUE LOTUS", "CHQ000123A", "",
                                         "499.00", "")])[0]
    url = org_url(world, f"/cheque-payments/{cheque.json()['id']}/clear")
    mismatch = client.post(url, json={"bank_transaction_id": wrong["id"]},
                           headers=world.auth("accountant"))
    assert mismatch.status_code == 409
    right = import_rows(client, world, [(day(0), "CLG CHQ 000123 BLUE LOTUS", "CHQ000123", "",
                                         "500.00", "")])[0]
    assert client.post(url, json={"bank_transaction_id": right["id"]},
                       headers=world.auth("staff")).status_code == 403
    cleared = client.post(url, json={"bank_transaction_id": right["id"]},
                          headers=world.auth("accountant"))
    assert cleared.status_code == 200, cleared.text
    assert cleared.json()["status"] == "confirmed"
    assert balance(client, world, world.second_invoice_id) == 0
    assert session.scalar(select(PaymentReceipt).where(
        PaymentReceipt.payment_id == cheque.json()["id"]))
    reuse = record_cheque(client, world, number="000999", amount=50_000,
                          invoice_id=world.invoice_id).json()
    reuse_attempt = client.post(org_url(world, f"/cheque-payments/{reuse['id']}/clear"),
                                json={"bank_transaction_id": right["id"]},
                                headers=world.auth("accountant"))
    assert reuse_attempt.status_code == 409  # one bank credit proves one payment


def test_bounced_cheque_is_cancelled(client, world):
    cheque = record_cheque(client, world, number="000555").json()
    bounced = client.post(org_url(world, f"/cheque-payments/{cheque['id']}/bounce"),
                          json={"reason": "Insufficient funds"},
                          headers=world.auth("accountant"))
    assert bounced.json()["status"] == "cancelled"
    assert "returned" in bounced.json()["cancel_reason"]
    assert balance(client, world, world.second_invoice_id) == 50_000
    bad = client.post(org_url(world, "/cheque-payments"), headers=world.auth("staff"), json={
        "customer_id": str(world.customer_id), "amount_paise": 1, "cheque_number": "12AB56",
        "bank_name": "X Bank", "cheque_date": today(), "received_on": today(),
        "received_by": str(world.users["staff"])})
    assert bad.status_code == 400


# -- documents and OCR ------------------------------------------------------------------------

def upload_doc(client, world, document_type="invoice", content=PDF, content_type="application/pdf",
               role="accountant"):
    return client.post(org_url(world, "/financial-documents"), headers=world.auth(role),
                       data={"document_type": document_type},
                       files={"file": ("doc.pdf", content, content_type)})


@pytest.fixture
def supplier(session, world):
    row = Supplier(organization_id=world.org_id, name="Indigo Components")
    session.add(row)
    session.commit()
    return row


def test_ocr_unavailable_manual_entry_creates_draft_invoice(client, session, world, supplier):
    uploaded = upload_doc(client, world)
    assert uploaded.status_code == 201, uploaded.text
    extraction = uploaded.json()
    assert extraction["status"] == "ocr_unavailable" and "manually" in extraction["error"]
    stored = session.scalar(select(DocumentBlob).where(DocumentBlob.organization_id
                                                       == world.org_id))
    assert stored is not None and bytes(stored.content) == PDF  # durable, shared storage
    content = client.get(org_url(world, f"/financial-documents/{extraction['document_id']}"
                                        "/content"), headers=world.auth("staff"))
    assert content.content == PDF
    base = org_url(world, f"/document-extractions/{extraction['id']}")
    assert client.post(f"{base}/apply", headers=world.auth("accountant")).status_code == 409
    invalid = client.post(f"{base}/verify", headers=world.auth("accountant"),
                          json={"data": {"kind": "payable", "number": "SUP-1", "items": []}})
    assert invalid.status_code == 400
    data = {"kind": "payable", "supplier_id": str(supplier.id), "number": "SUP-1",
            "items": [{"description": "Bolt M8", "quantity": 10, "unit_price_paise": 1_000,
                       "tax_rate_bps": 1800, "product_code": "BOLT-M8"}]}
    assert client.post(f"{base}/verify", headers=world.auth("staff"),
                       json={"data": data}).status_code == 403
    verified = client.post(f"{base}/verify", headers=world.auth("accountant"),
                           json={"data": data})
    assert verified.json()["status"] == "verified"
    applied = client.post(f"{base}/apply", headers=world.auth("accountant"))
    assert applied.status_code == 200, applied.text
    invoice = session.get(Invoice, applied.json()["applied_entity_id"])
    assert invoice.status == "draft" and invoice.total_paise == 11_800
    item = session.scalar(select(InvoiceItem).where(InvoiceItem.invoice_id == invoice.id))
    assert item.product_code == "BOLT-M8"
    assert client.post(f"{base}/apply", headers=world.auth("accountant")).status_code == 409


def test_teammate_extractor_output_stays_unverified(client, world, monkeypatch):
    monkeypatch.setenv("DOCUMENT_EXTRACTOR_ENTRYPOINT", "tests.fake_teammate:extractor")
    get_settings.cache_clear()
    teammate.reset_cache()
    status = client.get(org_url(world, "/reconciliation/engine-status"),
                        headers=world.auth("staff")).json()["document_extractor"]
    assert status["available"] is True and status["extractor"] == "fake-ocr"
    extraction = upload_doc(client, world).json()
    assert extraction["status"] == "extracted" and extraction["extractor"] == "fake-ocr"
    assert extraction["extracted"]["number"] == "SUP-77"
    assert extraction["verified_data"] is None and extraction["applied_entity_id"] is None


def test_document_upload_validation(client, world):
    assert upload_doc(client, world, content=b"not a pdf").status_code == 400
    assert upload_doc(client, world, content_type="text/html").status_code == 400
    assert upload_doc(client, world, document_type="passport").status_code == 400
    assert upload_doc(client, world, content=PDF + b"0" * 4096).status_code == 413
    assert upload_doc(client, world, role="staff").status_code == 201
    foreign = client.get(org_url(world, "/document-extractions"), headers=world.foreign_auth())
    assert foreign.status_code == 404


def test_credit_note_and_payment_receipt_documents(client, session, world):
    credit = upload_doc(client, world, document_type="credit_note").json()
    base = org_url(world, f"/document-extractions/{credit['id']}")
    client.post(f"{base}/verify", headers=world.auth("accountant"), json={"data": {
        "invoice_id": str(world.invoice_id), "amount_paise": 5_000, "reason": "Damaged units"}})
    applied = client.post(f"{base}/apply", headers=world.auth("accountant")).json()
    adjustment = session.get(FinancialAdjustment, applied["applied_entity_id"])
    assert adjustment.status == "proposed" and adjustment.amount_paise == -5_000
    assert balance(client, world, world.invoice_id) == 100_000  # proposal only
    approve = org_url(world, f"/financial-adjustments/{adjustment.id}/approve")
    assert client.post(approve, headers=world.auth("accountant")).status_code == 403
    assert client.post(approve, headers=world.auth("admin")).status_code == 200
    assert balance(client, world, world.invoice_id) == 95_000
    receipt = upload_doc(client, world, document_type="payment_receipt").json()
    rbase = org_url(world, f"/document-extractions/{receipt['id']}")
    client.post(f"{rbase}/verify", headers=world.auth("accountant"), json={"data": {
        "customer_id": str(world.customer_id), "invoice_id": str(world.second_invoice_id),
        "method": "rtgs", "amount_paise": 50_000, "paid_on": today(),
        "reference": "UTIBR52026121500001"}})
    submission_id = client.post(f"{rbase}/apply", headers=world.auth("accountant")).json()[
        "applied_entity_id"]
    submission = client.get(org_url(world, f"/payment-submissions/{submission_id}"),
                            headers=world.auth("accountant")).json()["submission"]
    assert submission["status"] == "pending" and submission["submitted_by_type"] == "staff"
    assert balance(client, world, world.second_invoice_id) == 50_000


# -- duplicate invoice detection --------------------------------------------------------------

def test_duplicate_detection_baseline_and_teammate(client, session, world, monkeypatch):
    original = session.get(Invoice, world.invoice_id)
    session.add(InvoiceItem(organization_id=world.org_id, invoice_id=original.id,
                            description="Teak chairs", quantity=1, unit_price_paise=100_000,
                            line_total_paise=100_000))
    copy = Invoice(organization_id=world.org_id, customer_id=world.customer_id,
                   number="INV-100-DUP", status="draft", total_paise=100_000,
                   subtotal_paise=100_000, issue_date=original.issue_date)
    session.add(copy)
    session.commit()
    result = client.get(org_url(world, f"/invoices/{copy.id}/duplicate-check"),
                        headers=world.auth("staff")).json()
    assert result["engine"] == "deterministic_baseline"
    assert result["fallback_reason"] == "not_configured"
    assert result["warnings"][0]["invoice_id"] == str(world.invoice_id)
    assert result["warnings"][0]["factors"]["amount_equal"] is True
    assert session.get(Invoice, copy.id) is not None  # warnings never delete or merge
    draft = client.post(org_url(world, "/invoices/duplicate-check"), headers=world.auth("staff"),
                        json={"number": "inv 101", "customer_id": str(world.customer_id),
                              "total_paise": 50_000})
    assert draft.json()["warnings"][0]["invoice_number"] == "INV-101"
    unrelated = client.post(org_url(world, "/invoices/duplicate-check"),
                            headers=world.auth("staff"),
                            json={"number": "ZX-9", "customer_id": str(world.other_customer_id),
                                  "total_paise": 123})
    assert unrelated.json()["warnings"] == []
    monkeypatch.setenv("DUPLICATE_DETECTOR_ENTRYPOINT", "tests.fake_teammate:detector")
    get_settings.cache_clear()
    teammate.reset_cache()
    teammate_result = client.get(org_url(world, f"/invoices/{copy.id}/duplicate-check"),
                                 headers=world.auth("staff")).json()
    assert teammate_result["engine"] == "teammate"
    assert teammate_result["version"] == "fake-dup-0.0"


# -- three-way verification -------------------------------------------------------------------

def make_po(client, world, supplier, number="PO-1"):
    response = client.post(org_url(world, "/purchase-orders"), headers=world.auth("staff"), json={
        "supplier_id": str(supplier.id), "number": number, "order_date": today(),
        "lines": [{"product_code": "bolt-m8", "description": "Bolt M8", "quantity": 100,
                   "unit_price_paise": 1_000, "tax_rate_bps": 1800},
                  {"product_code": "NUT-M8", "description": "Nut M8", "quantity": 100,
                   "unit_price_paise": 500, "tax_rate_bps": 1800}]})
    assert response.status_code == 201, response.text
    return response.json()


def supplier_invoice(session, world, supplier, number, lines):
    from app.services.invoices import recalculate
    invoice = Invoice(organization_id=world.org_id, kind="payable", supplier_id=supplier.id,
                      number=number, status="issued", total_paise=0)
    session.add(invoice)
    session.flush()
    for position, (code, description, qty, price, tax) in enumerate(lines):
        session.add(InvoiceItem(organization_id=world.org_id, invoice_id=invoice.id,
                                description=description, quantity=qty, unit_price_paise=price,
                                tax_rate_bps=tax, product_code=code, position=position))
    recalculate(session, invoice)
    session.commit()
    return invoice


def check(client, world, invoice, po, role="accountant", **extra):
    return client.post(org_url(world, f"/invoices/{invoice.id}/three-way-check"),
                       headers=world.auth(role),
                       json={"purchase_order_id": po["id"]} | extra)


def test_three_way_partial_delivery_discrepancy_and_resolution(client, session, world,
                                                               supplier):
    po = make_po(client, world, supplier)
    receipt = client.post(org_url(world, f"/purchase-orders/{po['id']}/goods-receipts"),
                          headers=world.auth("staff"), json={
                              "number": "GRN-1", "received_on": today(),
                              "lines": [{"product_code": "BOLT-M8", "quantity_received": 60},
                                        {"product_code": "NUT-M8", "quantity_received": 100}]})
    assert receipt.status_code == 201, receipt.text
    assert receipt.json()["received_quantities"] == {"BOLT-M8": 60, "NUT-M8": 100}
    invoice = supplier_invoice(session, world, supplier, "SUP-INV-1",
                               [("BOLT-M8", "Bolt M8", 80, 1_100, 1800),
                                ("NUT-M8", "Nut M8", 100, 500, 1200)])
    assert check(client, world, invoice, po, role="staff").status_code == 403
    result = check(client, world, invoice, po)
    assert result.status_code == 201, result.text
    body = result.json()
    codes = {d["code"] for d in body["discrepancies"] if d["severity"] == "blocking"}
    assert {"quantity_exceeds_received", "unit_price_mismatch", "tax_rate_mismatch",
            "total_mismatch"} <= codes
    assert "partial_delivery" in {d["code"] for d in body["discrepancies"]}
    assert body["status"] == "discrepancy" and body["payment_hold"] is True
    readiness = client.get(org_url(world, f"/invoices/{invoice.id}/payment-readiness"),
                           headers=world.auth("staff")).json()
    assert readiness["ready_for_payment_approval"] is False
    resolve = org_url(world, f"/three-way-matches/{body['id']}/resolve")
    assert client.post(resolve, json={"note": "Price increase agreed by email"},
                       headers=world.auth("accountant")).status_code == 403
    resolved = client.post(resolve, json={"note": "Price increase agreed by email"},
                           headers=world.auth("admin"))
    assert resolved.json()["status"] == "resolved" and resolved.json()["payment_hold"] is False
    assert client.get(org_url(world, f"/invoices/{invoice.id}/payment-readiness"),
                      headers=world.auth("staff")).json()["ready_for_payment_approval"] is True
    assert session.scalar(select(Payment).where(Payment.organization_id == world.org_id)) \
        is None  # nothing was paid


def test_three_way_matched_across_partial_invoices(client, session, world, supplier):
    po = make_po(client, world, supplier, number="PO-2")
    client.post(org_url(world, f"/purchase-orders/{po['id']}/goods-receipts"),
                headers=world.auth("staff"), json={
                    "number": "GRN-2", "received_on": today(),
                    "lines": [{"product_code": "BOLT-M8", "quantity_received": 50}]})
    first = supplier_invoice(session, world, supplier, "SUP-INV-2",
                             [(None, "Bolt M8", 50, 1_000, 1800)])
    ok = check(client, world, first, po).json()
    assert ok["status"] == "matched" and ok["payment_hold"] is False
    assert ok["summary"]["invoiced_quantities"] == {"BOLT-M8": 50}
    second = supplier_invoice(session, world, supplier, "SUP-INV-3",
                              [("BOLT-M8", "Bolt M8", 10, 1_000, 1800)])
    over = check(client, world, second, po).json()
    assert over["status"] == "discrepancy"
    assert any(d["code"] == "quantity_exceeds_received" and d["actual"] == 60
               for d in over["discrepancies"])
    client.post(org_url(world, f"/purchase-orders/{po['id']}/goods-receipts"),
                headers=world.auth("staff"), json={
                    "number": "GRN-3", "received_on": today(),
                    "lines": [{"product_code": "BOLT-M8", "quantity_received": 50}]})
    rerun = check(client, world, second, po).json()
    assert rerun["status"] == "matched"
    current = client.get(org_url(world, f"/invoices/{second.id}/three-way-check"),
                         headers=world.auth("staff")).json()
    assert current["id"] == rerun["id"]


def test_three_way_validation(client, session, world, supplier):
    po = make_po(client, world, supplier, number="PO-3")
    unknown = client.post(org_url(world, f"/purchase-orders/{po['id']}/goods-receipts"),
                          headers=world.auth("staff"), json={
                              "number": "GRN-X", "received_on": today(),
                              "lines": [{"product_code": "WASHER", "quantity_received": 1}]})
    assert unknown.status_code == 400
    receivable = session.get(Invoice, world.invoice_id)
    assert check(client, world, receivable, po).status_code == 404
    other = Supplier(organization_id=world.org_id, name="Other Supplies")
    session.add(other)
    session.commit()
    foreign_invoice = supplier_invoice(session, world, other, "OTH-1",
                                       [("BOLT-M8", "Bolt M8", 1, 1_000, 1800)])
    assert check(client, world, foreign_invoice, po).status_code == 400
