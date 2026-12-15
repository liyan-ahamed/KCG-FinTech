"""Rule-based and ML reconciliation, confirmations, multi-invoice allocation, external payment
verification, reversals, gateway settlements and labelled feedback. Fictional data only."""

from uuid import uuid4

import pytest
from sqlalchemy import select

from app.core.config import get_settings
from app.integrations import teammate
from app.integrations.matching import (
    CandidateInvoice,
    IncomingTransaction,
    MatchCandidate,
    MatchInput,
    MatchResult,
)
from app.models import AuditLog, Invoice, Payment, ReconciliationDecision
from tests.conftest import portal_headers
from tests.phase5_support import balance, day, import_rows, org_url

PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 64


@pytest.fixture(autouse=True)
def no_model(monkeypatch):
    for name in ("RECONCILIATION_MODEL_ENTRYPOINT", "RECONCILIATION_MODEL_PATH",
                 "RECONCILIATION_MODEL_CALIBRATED", "DUPLICATE_DETECTOR_ENTRYPOINT",
                 "DOCUMENT_EXTRACTOR_ENTRYPOINT"):
        monkeypatch.delenv(name, raising=False)
    get_settings.cache_clear()
    teammate.reset_cache()
    yield
    teammate.reset_cache()


def use_model(monkeypatch, factory: str, calibrated: bool = False):
    monkeypatch.setenv("RECONCILIATION_MODEL_ENTRYPOINT", f"tests.fake_teammate:{factory}")
    monkeypatch.setenv("RECONCILIATION_MODEL_PATH", "/models/fake-artifact.json")
    monkeypatch.setenv("RECONCILIATION_MODEL_CALIBRATED", "true" if calibrated else "false")
    get_settings.cache_clear()
    teammate.reset_cache()


def recommend(client, world, txn_id):
    response = client.post(org_url(world, f"/bank-transactions/{txn_id}/recommendations"),
                           headers=world.auth("accountant"))
    assert response.status_code == 201, response.text
    return response.json()


def confirm(client, world, txn_id, allocations, role="accountant", **extra):
    body = {"allocations": [{"invoice_id": str(i), "amount_paise": a} for i, a in allocations]}
    return client.post(org_url(world, f"/bank-transactions/{txn_id}/confirm"),
                       json=body | extra, headers=world.auth(role))


def credit(client, world, narration, ref, rupees, offset=-1):
    return import_rows(client, world, [(day(offset), narration, ref, "", rupees, "")])[0]


# -- interface validation ---------------------------------------------------------------------

def test_match_interface_schema_rules():
    with pytest.raises(ValueError):
        MatchResult(candidates=[], model_version="m", requires_manual_review=False,
                    no_match=True)
    with pytest.raises(ValueError):
        MatchResult(candidates=[], model_version="m")  # empty must be declared no_match
    invoice = uuid4()
    with pytest.raises(ValueError):
        MatchCandidate(invoice_ids=[invoice], score=1.2, factors={})
    with pytest.raises(ValueError):
        MatchCandidate(invoice_ids=[invoice], score=0.5, factors={},
                       allocations=[{"invoice_id": str(uuid4()), "amount_paise": 1}])
    # 1.0 recommenders (no 1.1 fields) still validate.
    MatchResult.model_validate({"candidates": [{"invoice_ids": [str(invoice)], "score": 0.3,
                                                "factors": {"x": 1}}], "model_version": "v1"})


def test_rule_engine_never_matches_on_amount_alone():
    from datetime import UTC, datetime

    from app.integrations.rule_matcher import RuleBasedMatcher
    org, customer = uuid4(), uuid4()
    data = MatchInput(
        transaction=IncomingTransaction(id=uuid4(), organization_id=org,
                                        booked_at=datetime.now(UTC), amount_paise=5_000,
                                        description="IMPS 123456789012 UNKNOWN PAYER"),
        candidates=[CandidateInvoice(id=uuid4(), customer_id=customer, number="INV-9",
                                     outstanding_paise=5_000)],
        customers=[{"id": customer, "name": "Saffron Foods"}])
    result = RuleBasedMatcher().recommend(data)
    assert result.no_match and result.candidates == []


# -- rule-based recommendations and confirmation ----------------------------------------------

def test_upi_payment_with_invoice_reference_full_flow(client, session, world):
    txn = credit(client, world, "UPI/634500000001/BLUE LOTUS/INV-100", "634500000001",
                 "1,000.00")
    rec = recommend(client, world, txn["id"])
    assert rec["engine"] == "rule_based" and rec["model_version"] == "rule-based-v1"
    assert rec["fallback_reason"] == "not_configured" and rec["scores_calibrated"] is False
    top = rec["candidates"][0]
    assert top["invoice_ids"] == [str(world.invoice_id)]
    assert top["factors"]["reference_exact"] is True
    assert top["factors"]["amount_match"] == "exact_outstanding"
    assert balance(client, world, world.invoice_id) == 100_000  # recommendation: no write
    staff = confirm(client, world, txn["id"], [(world.invoice_id, 100_000)], role="staff",
                    recommendation_id=rec["id"])
    assert staff.status_code == 403
    done = confirm(client, world, txn["id"], [(world.invoice_id, 100_000)],
                   recommendation_id=rec["id"])
    assert done.status_code == 200, done.text
    assert done.json()["decision"]["action"] == "confirmed"
    assert done.json()["transaction"]["status"] == "confirmed"
    assert balance(client, world, world.invoice_id) == 0
    payment = session.get(Payment, done.json()["payment_id"])
    assert payment.method == "upi" and payment.verification_source == "bank_statement"
    assert payment.status == "confirmed" and payment.bank_transaction_id is not None
    again = confirm(client, world, txn["id"], [(world.second_invoice_id, 1)])
    assert again.status_code == 409
    assert session.scalar(select(AuditLog).where(AuditLog.action == "reconciliation.confirmed",
                                                 AuditLog.entity_id == txn["id"]))


def test_neft_partial_payment_by_customer_name_and_later_remainder(client, session, world):
    txn = credit(client, world, "NEFT-HDFC0000001-BLUE LOTUS TRADERS", "HDFC0000001",
                 "300.00")
    rec = recommend(client, world, txn["id"])
    candidate_ids = {tuple(c["invoice_ids"]) for c in rec["candidates"]}
    assert (str(world.invoice_id),) in candidate_ids
    partial = next(c for c in rec["candidates"] if c["invoice_ids"] == [str(world.invoice_id)])
    assert partial["factors"]["amount_match"] == "partial_payment"
    assert partial["factors"]["customer_name_similarity"] >= 0.6
    # Correct the suggestion: split 200 + 100 rupees across both invoices, leave 0 unapplied.
    done = confirm(client, world, txn["id"], [(world.invoice_id, 20_000)],
                   recommendation_id=rec["id"], acknowledge_ambiguity=True)
    assert done.status_code == 200, done.text
    assert done.json()["transaction"]["status"] == "partially_matched"
    assert done.json()["unapplied_paise"] == 10_000
    payment = session.get(Payment, done.json()["payment_id"])
    assert payment.requires_review and "Unapplied" in payment.review_reason
    rest = confirm(client, world, txn["id"], [(world.second_invoice_id, 10_000)])
    assert rest.status_code == 200, rest.text
    assert rest.json()["transaction"]["status"] == "confirmed"
    assert rest.json()["payment_id"] == done.json()["payment_id"]
    assert balance(client, world, world.invoice_id) == 80_000
    assert balance(client, world, world.second_invoice_id) == 40_000


def test_one_payment_multiple_invoices_combination(client, world):
    txn = credit(client, world, "IMPS 555500001111 BLUE LOTUS", "555500001111", "1,500.00")
    rec = recommend(client, world, txn["id"])
    combo = next(c for c in rec["candidates"] if len(c["invoice_ids"]) == 2)
    assert combo["factors"]["amount_match"] == "combination_exact_sum"
    assert sorted(combo["invoice_ids"]) == sorted([str(world.invoice_id),
                                                   str(world.second_invoice_id)])
    allocations = [(a["invoice_id"], a["amount_paise"]) for a in combo["allocations"]]
    done = confirm(client, world, txn["id"], allocations, recommendation_id=rec["id"],
                   acknowledge_ambiguity=True)
    assert done.status_code == 200, done.text
    assert balance(client, world, world.invoice_id) == 0
    assert balance(client, world, world.second_invoice_id) == 0


def test_multiple_payments_to_one_invoice(client, world):
    first = credit(client, world, "UPI/600000000001/BLUE LOTUS/INV-100", "600000000001",
                   "400.00", offset=-2)
    second = credit(client, world, "UPI/600000000002/BLUE LOTUS/INV-100", "600000000002",
                    "600.00")
    assert confirm(client, world, first["id"], [(world.invoice_id, 40_000)]).status_code == 200
    assert confirm(client, world, second["id"], [(world.invoice_id, 60_000)]).status_code == 200
    assert balance(client, world, world.invoice_id) == 0


def test_allocation_limits_and_customer_rules(client, world, session):
    txn = credit(client, world, "UPI/700000000001/BLUE LOTUS", "700000000001", "100.00")
    over_payment = confirm(client, world, txn["id"], [(world.invoice_id, 10_001)])
    assert over_payment.status_code == 400
    duplicate_line = confirm(client, world, txn["id"], [(world.invoice_id, 100),
                                                        (world.invoice_id, 100)])
    assert duplicate_line.status_code == 400
    other_customer_invoice = Invoice(organization_id=world.org_id,
                                     customer_id=world.other_customer_id, number="INV-200",
                                     status="issued", total_paise=5_000, subtotal_paise=5_000)
    session.add(other_customer_invoice)
    session.commit()
    mixed = confirm(client, world, txn["id"], [(world.invoice_id, 5_000),
                                               (other_customer_invoice.id, 5_000)])
    assert mixed.status_code == 400
    big = credit(client, world, "UPI/700000000002/BLUE LOTUS", "700000000002", "2,000.00")
    over_invoice = confirm(client, world, big["id"], [(world.second_invoice_id, 50_001)])
    assert over_invoice.status_code == 400  # exceeds the invoice balance
    no_alloc = confirm(client, world, big["id"], [])
    assert no_alloc.status_code == 400  # needs customer_id to book unapplied funds
    unapplied = confirm(client, world, big["id"], [], customer_id=str(world.customer_id))
    assert unapplied.status_code == 200
    assert unapplied.json()["transaction"]["status"] == "partially_matched"
    assert unapplied.json()["unapplied_paise"] == 200_000
    foreign = confirm(client, world, big["id"], [(world.invoice_id, 1)])
    assert foreign.status_code == 200  # remainder can be applied later


def test_ambiguous_recommendation_requires_acknowledgement(client, session, world):
    session.add(Invoice(organization_id=world.org_id, customer_id=world.customer_id,
                        number="INV-102", status="issued", total_paise=50_000,
                        subtotal_paise=50_000, due_date=session.get(Invoice, world.invoice_id)
                        .due_date))
    session.commit()
    txn = credit(client, world, "UPI/800000000001/BLUE LOTUS", "800000000001", "500.00")
    rec = recommend(client, world, txn["id"])
    assert rec["candidates"][0]["factors"].get("ambiguous") is True
    target = rec["candidates"][0]["invoice_ids"][0]
    blocked = confirm(client, world, txn["id"], [(target, 50_000)], recommendation_id=rec["id"])
    assert blocked.status_code == 409 and "ambiguous" in blocked.json()["detail"]
    ok = confirm(client, world, txn["id"], [(target, 50_000)], recommendation_id=rec["id"],
                 acknowledge_ambiguity=True)
    assert ok.status_code == 200


def test_unmatched_reject_no_match_and_reopen(client, world):
    txn = credit(client, world, "IMPS 900000000001 SOMEONE ELSE", "900000000001", "77.00")
    rec = recommend(client, world, txn["id"])
    assert rec["no_match"] is True and rec["candidates"] == []
    detail = client.get(org_url(world, f"/bank-transactions/{txn['id']}"),
                        headers=world.auth("staff")).json()
    assert detail["transaction"]["status"] == "unmatched"
    nm = client.post(org_url(world, f"/bank-transactions/{txn['id']}/no-match"),
                     json={"reason": "Refund from a vendor"}, headers=world.auth("accountant"))
    assert nm.status_code == 200 and nm.json()["action"] == "no_match"
    reopened = client.post(org_url(world, f"/bank-transactions/{txn['id']}/reopen"),
                           json={"reason": "Customer called"}, headers=world.auth("accountant"))
    assert reopened.json()["status"] == "unmatched"
    txn2 = credit(client, world, "UPI/900000000002/BLUE LOTUS/INV-100", "900000000002",
                  "1,000.00")
    rec2 = recommend(client, world, txn2["id"])
    rejected = client.post(org_url(world, f"/bank-transactions/{txn2['id']}/"
                                          "reject-recommendation"),
                           json={"recommendation_id": rec2["id"], "reason": "Wrong customer"},
                           headers=world.auth("accountant"))
    assert rejected.status_code == 200 and rejected.json()["action"] == "rejected"
    assert client.get(org_url(world, f"/bank-transactions/{txn2['id']}"),
                      headers=world.auth("accountant")).json()["transaction"]["status"] \
        == "unmatched"


def test_reverse_confirmed_match_and_rematch(client, session, world):
    txn = credit(client, world, "UPI/910000000001/BLUE LOTUS/INV-100", "910000000001",
                 "1,000.00")
    done = confirm(client, world, txn["id"], [(world.invoice_id, 100_000)])
    payment_id = done.json()["payment_id"]
    assert client.post(org_url(world, f"/bank-transactions/{txn['id']}/reverse"),
                       json={"reason": "Wrong invoice"},
                       headers=world.auth("accountant")).status_code == 403
    reversed_ = client.post(org_url(world, f"/bank-transactions/{txn['id']}/reverse"),
                            json={"reason": "Wrong invoice"}, headers=world.auth("admin"))
    assert reversed_.status_code == 200 and reversed_.json()["action"] == "reversed"
    payment = session.get(Payment, payment_id)
    session.refresh(payment)
    assert payment.status == "cancelled" and payment.bank_transaction_id is None
    assert balance(client, world, world.invoice_id) == 100_000
    again = confirm(client, world, txn["id"], [(world.second_invoice_id, 50_000)])
    assert again.status_code == 200
    assert again.json()["payment_id"] != payment_id


def test_reclassify_and_gateway_settlement(client, session, world):
    settlement = credit(client, world, "RAZORPAY SOFTWARE PVT LTD", "RZPSETL900001", "980.00")
    assert settlement["classification"] == "gateway_settlement"
    blocked = recommend_raw = client.post(
        org_url(world, f"/bank-transactions/{settlement['id']}/recommendations"),
        headers=world.auth("accountant"))
    assert blocked.status_code == 409 and recommend_raw  # never a customer payment
    payment = Payment(organization_id=world.org_id, customer_id=world.customer_id,
                      amount_paise=100_000, status="confirmed", method="razorpay",
                      provider="razorpay", provider_payment_id=f"pay_{uuid4().hex[:14]}",
                      settlement_status="unsettled")
    session.add(payment)
    session.commit()
    too_big = client.post(org_url(world, f"/bank-transactions/{settlement['id']}/"
                                         "gateway-settlement"),
                          json={"payment_ids": []}, headers=world.auth("accountant"))
    assert too_big.status_code == 422
    linked = client.post(org_url(world, f"/bank-transactions/{settlement['id']}/"
                                        "gateway-settlement"),
                         json={"payment_ids": [str(payment.id)]},
                         headers=world.auth("accountant"))
    assert linked.status_code == 200, linked.text
    session.refresh(payment)
    assert payment.settlement_status == "settled"
    assert str(payment.settlement_transaction_id) == settlement["id"]
    assert session.scalar(select(Payment).where(
        Payment.bank_transaction_id == settlement["id"])) is None  # no second income record
    misc = credit(client, world, "INTEREST CREDIT", "INT0001", "5.00")
    moved = client.post(org_url(world, f"/bank-transactions/{misc['id']}/reclassify"),
                        json={"classification": "other", "reason": "Bank interest"},
                        headers=world.auth("accountant"))
    assert moved.json()["classification"] == "other" and moved.json()["status"] == "ignored"


def test_cross_source_duplicate_reference_is_refused(client, session, world):
    session.add(Payment(organization_id=world.org_id, customer_id=world.customer_id,
                        amount_paise=1_000, status="confirmed", method="bank",
                        external_reference="UTR920000000001"))
    session.commit()
    txn = credit(client, world, "NEFT UTR920000000001 BLUE LOTUS", "UTR920000000001", "10.00")
    duplicate = confirm(client, world, txn["id"], [(world.invoice_id, 1_000)])
    assert duplicate.status_code == 409


def test_isolation_foreign_org_and_foreign_invoice(client, world, session):
    txn = credit(client, world, "UPI/930000000001/BLUE LOTUS", "930000000001", "10.00")
    assert client.post(org_url(world, f"/bank-transactions/{txn['id']}/recommendations"),
                       headers=world.foreign_auth()).status_code == 404
    other = f"/api/v1/organizations/{world.other_org_id}/bank-transactions/{txn['id']}"
    assert client.get(other, headers=world.foreign_auth()).status_code == 404
    from app.models import Customer
    foreign_customer = Customer(organization_id=world.other_org_id, name="Blue Lotus")
    session.add(foreign_customer)
    session.flush()
    foreign_invoice = Invoice(organization_id=world.other_org_id, customer_id=foreign_customer.id,
                              number="INV-100", status="issued", total_paise=1_000,
                              subtotal_paise=1_000)
    session.add(foreign_invoice)
    session.commit()
    attempt = confirm(client, world, txn["id"], [(foreign_invoice.id, 1_000)])
    assert attempt.status_code == 400
    rec = recommend(client, world, txn["id"])
    assert all(str(foreign_invoice.id) not in c["invoice_ids"] for c in rec["candidates"])


# -- ML integration ---------------------------------------------------------------------------

def test_ml_model_used_when_available_and_validated(client, world, monkeypatch):
    use_model(monkeypatch, "good_matcher")
    status = client.get(org_url(world, "/reconciliation/engine-status"),
                        headers=world.auth("staff")).json()
    assert status["reconciliation_model"]["available"] is True
    assert status["reconciliation_model"]["model_version"] == "fake-xgb-0.0-test"
    txn = credit(client, world, "UPI/940000000001/BLUE LOTUS", "940000000001", "500.00")
    rec = recommend(client, world, txn["id"])
    assert rec["engine"] == "ml" and rec["model_version"] == "fake-xgb-0.0-test"
    assert rec["fallback_reason"] is None
    # The double claims calibration, but calibration was not verified for this deployment.
    assert rec["scores_calibrated"] is False
    assert rec["candidates"][0]["invoice_ids"] == [str(world.second_invoice_id)]
    assert balance(client, world, world.second_invoice_id) == 50_000  # model never writes
    done = confirm(client, world, txn["id"], [(world.second_invoice_id, 50_000)],
                   recommendation_id=rec["id"])
    assert done.json()["decision"]["action"] == "confirmed"
    assert done.json()["decision"]["model_version"] == "fake-xgb-0.0-test"


def test_ml_calibration_flag_only_when_verified(client, world, monkeypatch):
    use_model(monkeypatch, "good_matcher", calibrated=True)
    txn = credit(client, world, "UPI/940000000002/BLUE LOTUS", "940000000002", "500.00")
    assert recommend(client, world, txn["id"])["scores_calibrated"] is True


@pytest.mark.parametrize("factory,reason", [
    ("unknown_invoice_matcher", "invalid_model_output: candidate invoice was not offered"),
    ("over_allocating_matcher", "invalid_model_output: allocation"),
    ("raising_matcher", "model_error: RuntimeError"),
    ("auto_write_matcher", "invalid_model_output: schema"),
    ("missing_dependency", "import_failed: ImportError"),
    ("does_not_exist", "load_failed: AttributeError")])
def test_ml_failures_fall_back_to_rules_and_report_it(client, world, monkeypatch, factory,
                                                      reason):
    use_model(monkeypatch, factory)
    txn = credit(client, world, "UPI/950000000001/BLUE LOTUS/INV-100", "950000000001",
                 "1,000.00")
    rec = recommend(client, world, txn["id"])
    assert rec["engine"] == "rule_based" and rec["model_version"] == "rule-based-v1"
    assert rec["fallback_reason"].startswith(reason), rec["fallback_reason"]
    assert rec["candidates"][0]["invoice_ids"] == [str(world.invoice_id)]


def test_missing_teammate_package_reports_unavailable(client, world, monkeypatch):
    monkeypatch.setenv("RECONCILIATION_MODEL_ENTRYPOINT", "cashbridge_ml_absent.model:build")
    get_settings.cache_clear()
    teammate.reset_cache()
    status = client.get(org_url(world, "/reconciliation/engine-status"),
                        headers=world.auth("staff")).json()["reconciliation_model"]
    assert status["configured"] is True and status["available"] is False
    assert status["reason"].startswith("import_failed")


def test_batch_recommend_and_feedback_export(client, world, session):
    credit(client, world, "UPI/960000000001/BLUE LOTUS/INV-100", "960000000001", "1,000.00")
    txn = credit(client, world, "UPI/960000000002/BLUE LOTUS/INV-101", "960000000002", "500.00")
    batch = client.post(org_url(world, "/reconciliation/recommend-open"),
                        headers=world.auth("accountant")).json()
    assert batch["processed"] == 2 and batch["by_engine"] == {"rule_based": 2}
    assert batch["fallback_reasons"] == ["not_configured"]
    detail = client.get(org_url(world, f"/bank-transactions/{txn['id']}"),
                        headers=world.auth("accountant")).json()
    rec_id = detail["latest_recommendation"]["id"]
    confirm(client, world, txn["id"], [(world.invoice_id, 50_000)], recommendation_id=rec_id)
    feedback = client.get(org_url(world, "/reconciliation/feedback"),
                          headers=world.auth("accountant")).json()["items"]
    labelled = next(f for f in feedback if f["transaction_id"] == txn["id"])
    assert labelled["label"] == "corrected"
    assert labelled["recommended_invoice_ids"] == [str(world.second_invoice_id)]
    assert labelled["allocations"] == [{"invoice_id": str(world.invoice_id),
                                        "amount_paise": 50_000}]
    assert labelled["features"]["transaction"]["amount_paise"] == 50_000
    assert client.get(org_url(world, "/reconciliation/feedback"),
                      headers=world.auth("staff")).status_code == 403
    assert session.scalar(select(ReconciliationDecision).where(
        ReconciliationDecision.organization_id == world.org_id))


# -- external payment reporting ---------------------------------------------------------------

def report(client, headers, invoice_id, **fields):
    data = {"method": "google_pay", "amount_paise": "100000", "paid_on": fields.pop(
        "paid_on", None) or __import__("app.services.common", fromlist=["x"]).business_today()
        .isoformat(), "reference": "634599990001", "payer_name": "Blue Lotus"} | fields
    files = {"receipt": ("gpay.png", PNG, "image/png")}
    return client.post(f"/api/v1/portal/invoices/{invoice_id}/external-payments", data=data,
                       files=files, headers=headers)


def test_customer_reports_gpay_payment_then_accountant_verifies(client, session, world):
    headers = portal_headers(session, world)
    reported = report(client, headers, world.invoice_id)
    assert reported.status_code == 201, reported.text
    submission = reported.json()
    assert submission["status"] == "pending" and "reviewed_by" not in submission
    assert balance(client, world, world.invoice_id) == 100_000  # a screenshot is not money
    assert report(client, headers, world.invoice_id).status_code == 409  # duplicate reference
    listed = client.get("/api/v1/portal/external-payments", headers=headers).json()
    assert [s["id"] for s in listed] == [submission["id"]]
    base = org_url(world, f"/payment-submissions/{submission['id']}")
    evidence = client.get(f"{base}/evidence", headers=world.auth("accountant"))
    assert evidence.status_code == 200 and evidence.content == PNG
    no_bank = client.get(base, headers=world.auth("accountant")).json()
    assert no_bank["candidate_transactions"] == []
    txn = credit(client, world, "UPI/634599990001/BLUELOTUS@OKAXIS", "634599990001",
                 "1,000.00", offset=0)
    detail = client.get(base, headers=world.auth("accountant")).json()
    candidate = detail["candidate_transactions"][0]
    assert candidate["transaction"]["id"] == txn["id"]
    assert "reference_match" in candidate["reasons"]
    assert client.post(f"{base}/verify", json={"bank_transaction_id": txn["id"]},
                       headers=world.auth("staff")).status_code == 403
    verified = client.post(f"{base}/verify", json={"bank_transaction_id": txn["id"]},
                           headers=world.auth("accountant"))
    assert verified.status_code == 200, verified.text
    assert verified.json()["status"] == "verified"
    assert verified.json()["bank_transaction_id"] == txn["id"]
    assert balance(client, world, world.invoice_id) == 0
    payment = session.get(Payment, verified.json()["payment_id"])
    assert payment.method == "upi" and payment.method_detail == "google_pay"
    assert client.get("/api/v1/portal/external-payments",
                      headers=headers).json()[0]["status"] == "verified"


def test_verification_differences_rejection_and_withdrawal(client, session, world):
    headers = portal_headers(session, world)
    submission = report(client, headers, world.invoice_id, method="neft",
                        reference="SBIN0000099999", amount_paise="100000").json()
    txn = credit(client, world, "NEFT SBIN0000099999 BLUE LOTUS", "SBIN0000099999", "900.00",
                 offset=0)
    base = org_url(world, f"/payment-submissions/{submission['id']}")
    mismatch = client.post(f"{base}/verify", json={"bank_transaction_id": txn["id"]},
                           headers=world.auth("accountant"))
    assert mismatch.status_code == 409 and "amount" in mismatch.json()["detail"]
    ok = client.post(f"{base}/verify", json={"bank_transaction_id": txn["id"],
                                             "acknowledge_differences": True},
                     headers=world.auth("accountant"))
    assert ok.status_code == 200
    assert balance(client, world, world.invoice_id) == 10_000  # actual bank amount only
    second = report(client, headers, world.second_invoice_id, method="phonepe",
                    reference="T2612150000001", amount_paise="5000").json()
    rejected = client.post(org_url(world, f"/payment-submissions/{second['id']}/reject"),
                           json={"reason": "No such credit in bank"},
                           headers=world.auth("accountant"))
    assert rejected.json()["status"] == "rejected"
    third = report(client, headers, world.second_invoice_id, method="imps",
                   reference="IMPS12345678", amount_paise="5000").json()
    withdrawn = client.post(f"/api/v1/portal/external-payments/{third['id']}/withdraw",
                            headers=headers)
    assert withdrawn.json()["status"] == "cancelled"


def test_report_validation(client, session, world):
    headers = portal_headers(session, world)
    from datetime import timedelta

    from app.services.common import business_today
    future = (business_today() + timedelta(days=2)).isoformat()
    assert report(client, headers, world.invoice_id, paid_on=future).status_code == 400
    assert report(client, headers, world.invoice_id, method="bitcoin").status_code == 422
    bad_file = client.post(f"/api/v1/portal/invoices/{world.invoice_id}/external-payments",
                           data={"method": "upi", "amount_paise": "100", "paid_on":
                                 business_today().isoformat(), "reference": "634511112222"},
                           files={"receipt": ("x.png", b"not really a png", "image/png")},
                           headers=headers)
    assert bad_file.status_code == 400
    other = portal_headers(session, world, customer_id=world.other_customer_id)
    assert report(client, other, world.invoice_id).status_code == 404
