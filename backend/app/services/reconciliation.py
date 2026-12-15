"""Bank transaction reconciliation workflow.

recommend  -> engine (ML model when available, else rule-based) ranks candidate invoices;
              stored as a ReconciliationRecommendation. No financial write.
confirm    -> an accountant chooses allocations (accepting or correcting the recommendation).
              The bank credit becomes one verified Payment; allocations go through the locked
              allocation service. A ReconciliationDecision stores the labelled feedback.
reject / no_match / reopen / reverse / reclassify keep every step auditable.

Gateway settlements and cash deposits are never turned into customer payments.
"""

from datetime import UTC, datetime, time, timedelta
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.integrations import ml_matching
from app.integrations.matching import (
    CandidateInvoice,
    CustomerFeatures,
    HistoricalPaymentFeatures,
    IncomingTransaction,
    MatchInput,
)
from app.models import (
    BankTransaction,
    Customer,
    ExternalPaymentSubmission,
    Invoice,
    Payment,
    ReconciliationDecision,
    ReconciliationRecommendation,
)
from app.services.audit import audit
from app.services.bank_import import infer_method
from app.services.common import BadRequest, Conflict, NotFound, now
from app.services.invoices import outstanding_expr
from app.services.payment_safety import (
    AllocationLine,
    allocate_lines,
    allocated_total,
    cancel_payment,
    ensure_reference_unused,
    validate_plan,
)

OPEN_STATUSES = ("unmatched", "recommended", "partially_matched")
MAX_CANDIDATE_INVOICES = 500
MAX_HISTORY = 200


def get_transaction(session: Session, organization_id: UUID, transaction_id: UUID, *,
                    lock: bool = False) -> BankTransaction:
    query = select(BankTransaction).where(BankTransaction.organization_id == organization_id,
                                          BankTransaction.id == transaction_id)
    if lock:
        query = query.with_for_update()
    txn = session.scalar(query)
    if txn is None:
        raise NotFound("Bank transaction not found")
    return txn


def payment_for(session: Session, txn: BankTransaction) -> Payment | None:
    return session.scalar(select(Payment).where(Payment.organization_id == txn.organization_id,
                                                Payment.bank_transaction_id == txn.id))


def remaining_paise(session: Session, txn: BankTransaction) -> int:
    payment = payment_for(session, txn)
    if payment is None:
        return txn.amount_paise
    return payment.amount_paise - payment.refunded_paise - allocated_total(
        session, txn.organization_id, payment.id)


def _require_receipt(txn: BankTransaction) -> None:
    if txn.direction != "credit" or txn.classification != "customer_receipt":
        raise Conflict("Only customer receipts (credits) can be matched to invoices")


# -- engine input ---------------------------------------------------------------------------

def build_match_input(session: Session, txn: BankTransaction, *, amount_paise: int | None = None,
                      payer_name: str | None = None,
                      customer_id: UUID | None = None) -> MatchInput:
    """Only this organization's issued receivable invoices with a positive balance."""
    org = txn.organization_id
    outstanding = outstanding_expr.label("outstanding")
    window = get_settings().reconciliation_date_window_days
    query = (select(Invoice, outstanding)
             .where(Invoice.organization_id == org, Invoice.kind == "receivable",
                    Invoice.status == "issued", outstanding > 0)
             .order_by(Invoice.due_date.asc().nulls_last(), Invoice.number)
             .limit(MAX_CANDIDATE_INVOICES))
    booked = txn.booked_at.date()
    query = query.where((Invoice.issue_date.is_(None))
                        | (Invoice.issue_date <= booked + timedelta(days=window)))
    if customer_id is not None:
        query = query.where(Invoice.customer_id == customer_id)
    rows = session.execute(query).all()
    candidates = [CandidateInvoice(
        id=inv.id, customer_id=inv.customer_id, number=inv.number,
        outstanding_paise=int(out), total_paise=inv.total_paise, issue_date=inv.issue_date,
        due_date=None if inv.due_date is None else datetime.combine(inv.due_date, time(),
                                                                    tzinfo=UTC))
                  for inv, out in rows]
    customer_ids = {c.customer_id for c in candidates}
    customers = [CustomerFeatures(id=c.id, name=c.name, external_ref=c.external_ref)
                 for c in session.scalars(select(Customer).where(
                     Customer.organization_id == org, Customer.id.in_(customer_ids)))]
    history_rows = session.execute(
        select(Payment.customer_id, BankTransaction.reference, BankTransaction.description,
               Payment.amount_paise)
        .join(BankTransaction, (BankTransaction.id == Payment.bank_transaction_id)
              & (BankTransaction.organization_id == Payment.organization_id))
        .where(Payment.organization_id == org, Payment.status == "confirmed",
               Payment.customer_id.in_(customer_ids), BankTransaction.id != txn.id)
        .order_by(Payment.created_at.desc()).limit(MAX_HISTORY)).all()
    history = [HistoricalPaymentFeatures(customer_id=cid, transaction_reference=ref,
                                         description=desc, amount_paise=amount)
               for cid, ref, desc, amount in history_rows if cid]
    transaction = IncomingTransaction(
        id=txn.id, organization_id=org, booked_at=txn.booked_at,
        amount_paise=amount_paise if amount_paise is not None else txn.amount_paise,
        reference=txn.reference, external_id=txn.external_id, description=txn.description,
        account_identifier=txn.account_identifier or None, payer_name=payer_name)
    return MatchInput(transaction=transaction, candidates=candidates, customers=customers,
                      history=history)


def _features(data: MatchInput) -> dict:
    """Snapshot stored with feedback so the teammate can rebuild training rows."""
    return {"schema_version": data.schema_version,
            "transaction": data.transaction.model_dump(mode="json"),
            "candidate_invoice_ids": [str(c.id) for c in data.candidates[:100]],
            "candidate_count": len(data.candidates)}


# -- recommendations ------------------------------------------------------------------------

def recommend(session: Session, organization_id: UUID, transaction_id: UUID,
              actor_id: UUID | None) -> ReconciliationRecommendation:
    txn = get_transaction(session, organization_id, transaction_id, lock=True)
    _require_receipt(txn)
    if txn.status not in OPEN_STATUSES:
        raise Conflict("Transaction is not open for matching")
    remaining = remaining_paise(session, txn)
    if remaining <= 0:
        raise Conflict("Transaction is fully allocated")
    payment = payment_for(session, txn)
    submission = session.scalar(select(ExternalPaymentSubmission).where(
        ExternalPaymentSubmission.organization_id == organization_id,
        ExternalPaymentSubmission.bank_transaction_id == txn.id))
    data = build_match_input(session, txn, amount_paise=remaining,
                             payer_name=submission.payer_name if submission else None,
                             customer_id=payment.customer_id if payment else None)
    outcome = ml_matching.recommend(data)
    for previous in session.scalars(select(ReconciliationRecommendation).where(
            ReconciliationRecommendation.organization_id == organization_id,
            ReconciliationRecommendation.transaction_id == txn.id,
            ReconciliationRecommendation.status == "active")):
        previous.status = "superseded"
    result = outcome.result
    ranked = [c.model_dump(mode="json") for c in result.candidates]
    rec = ReconciliationRecommendation(
        organization_id=organization_id, transaction_id=txn.id,
        candidate_invoice_ids=[str(i) for i in result.candidates[0].invoice_ids]
        if result.candidates else [],
        scores={str(rank): c.score for rank, c in enumerate(result.candidates, start=1)},
        factors={"features": _features(data), "fallback_reason": outcome.fallback_reason},
        model_version=result.model_version, requires_review=True, engine=outcome.engine,
        fallback_reason=outcome.fallback_reason, candidates=ranked,
        no_match=result.no_match or not result.candidates,
        scores_calibrated=outcome.scores_calibrated, status="active", requested_by=actor_id)
    session.add(rec)
    if txn.status == "unmatched" and result.candidates:
        txn.status = "recommended"
    session.flush()
    audit(session, organization_id, "reconciliation.recommended", "bank_transaction", txn.id,
          actor_id=actor_id, after={"recommendation_id": str(rec.id), "engine": rec.engine,
                                    "model_version": rec.model_version,
                                    "fallback_reason": rec.fallback_reason,
                                    "candidates": len(ranked), "no_match": rec.no_match})
    return rec


def latest_recommendation(session: Session, organization_id: UUID,
                          transaction_id: UUID) -> ReconciliationRecommendation | None:
    return session.scalar(select(ReconciliationRecommendation).where(
        ReconciliationRecommendation.organization_id == organization_id,
        ReconciliationRecommendation.transaction_id == transaction_id)
        .order_by(ReconciliationRecommendation.created_at.desc()).limit(1))


def _is_ambiguous(rec: ReconciliationRecommendation | None) -> bool:
    if rec is None or not rec.candidates:
        return False
    top = rec.candidates[:2]
    return any(c.get("factors", {}).get("ambiguous") for c in top) or (
        len(top) == 2 and abs(top[0]["score"] - top[1]["score"]) < 0.10)


# -- confirmation ---------------------------------------------------------------------------

def confirm(session: Session, organization_id: UUID, transaction_id: UUID, *,
            allocations: list[AllocationLine], actor_id: UUID,
            customer_id: UUID | None = None, recommendation_id: UUID | None = None,
            acknowledge_ambiguity: bool = False, reason: str | None = None,
            submission: ExternalPaymentSubmission | None = None) -> tuple[Payment, ReconciliationDecision]:
    """Book the verified bank credit once and allocate it. Remaining amount stays unapplied."""
    txn = get_transaction(session, organization_id, transaction_id, lock=True)
    _require_receipt(txn)
    if txn.status not in OPEN_STATUSES:
        raise Conflict("Transaction is not open for matching")
    rec = None
    if recommendation_id is not None:
        rec = session.scalar(select(ReconciliationRecommendation).where(
            ReconciliationRecommendation.organization_id == organization_id,
            ReconciliationRecommendation.id == recommendation_id,
            ReconciliationRecommendation.transaction_id == txn.id))
        if rec is None:
            raise NotFound("Recommendation not found for this transaction")
        if rec.status != "active":
            raise Conflict("Recommendation is no longer active; request a new one")
        if _is_ambiguous(rec) and not acknowledge_ambiguity:
            raise Conflict("Recommendation is ambiguous; confirm with acknowledge_ambiguity")
    payment = payment_for(session, txn)
    if payment is not None and customer_id and payment.customer_id != customer_id:
        raise Conflict("Transaction is already booked for another customer")
    invoice_customers = set(session.scalars(select(Invoice.customer_id).where(
        Invoice.organization_id == organization_id,
        Invoice.id.in_([a.invoice_id for a in allocations]))))
    if len(invoice_customers) > 1:
        raise BadRequest("One payment can only be allocated to one customer's invoices")
    customer_id = (payment.customer_id if payment else None) or customer_id or (
        next(iter(invoice_customers)) if invoice_customers else None)
    if customer_id is None:
        raise BadRequest("customer_id is required when no invoice is allocated")
    customer = session.scalar(select(Customer).where(Customer.organization_id == organization_id,
                                                     Customer.id == customer_id))
    if customer is None:
        raise BadRequest("Customer not found in organization")
    available = txn.amount_paise if payment is None else remaining_paise(session, txn)
    lines = validate_plan(session, organization_id, customer_id, allocations, available)
    if payment is None:
        reference = txn.reference or txn.external_id
        ensure_reference_unused(session, organization_id, reference)
        payment = Payment(
            organization_id=organization_id, customer_id=customer_id,
            amount_paise=txn.amount_paise, status="confirmed",
            method=infer_method(txn.description, reference),
            method_detail=(submission.method if submission else None),
            external_reference=reference or f"BANKTXN-{txn.id}",
            verification_source="bank_statement", approved_by=actor_id, approved_at=now(),
            received_on=txn.booked_at.date(), recorded_by=actor_id,
            bank_transaction_id=txn.id, captured_at=txn.booked_at)
        session.add(payment)
        session.flush()
        audit(session, organization_id, "payment.verified_from_bank", "payment", payment.id,
              actor_id=actor_id, after={"bank_transaction_id": str(txn.id),
                                        "amount_paise": payment.amount_paise,
                                        "customer_id": str(customer_id),
                                        "submission_id": str(submission.id) if submission
                                        else None})
    allocate_lines(session, organization_id, payment, lines, actor_id)
    unapplied = payment.amount_paise - allocated_total(session, organization_id, payment.id)
    txn.status = "confirmed" if unapplied == 0 else "partially_matched"
    payment.requires_review = unapplied > 0
    payment.review_reason = (f"Unapplied {unapplied} paise awaiting allocation"
                             if unapplied > 0 else None)
    chosen = sorted(str(a.invoice_id) for a in allocations)
    recommended = sorted(rec.candidate_invoice_ids) if rec else None
    action = "confirmed" if rec is not None and chosen == recommended else "corrected"
    if rec is not None:
        rec.status = "accepted" if action == "confirmed" else "rejected"
    decision = ReconciliationDecision(
        organization_id=organization_id, transaction_id=txn.id,
        recommendation_id=rec.id if rec else None, payment_id=payment.id, actor_id=actor_id,
        action=action, reason=(reason or None),
        allocations=[{"invoice_id": str(a.invoice_id), "amount_paise": a.amount_paise}
                     for a in allocations],
        recommended_invoice_ids=recommended, model_version=rec.model_version if rec else None,
        engine=rec.engine if rec else None,
        features=(rec.factors or {}).get("features") if rec else None)
    session.add(decision)
    session.flush()
    audit(session, organization_id, f"reconciliation.{action}", "bank_transaction", txn.id,
          actor_id=actor_id, after={"payment_id": str(payment.id), "status": txn.status,
                                    "allocations": decision.allocations,
                                    "unapplied_paise": unapplied})
    return payment, decision


def _record(session: Session, txn: BankTransaction, actor_id: UUID, action: str,
            reason: str | None, rec: ReconciliationRecommendation | None = None,
            payment_id: UUID | None = None) -> ReconciliationDecision:
    decision = ReconciliationDecision(
        organization_id=txn.organization_id, transaction_id=txn.id,
        recommendation_id=rec.id if rec else None, payment_id=payment_id, actor_id=actor_id,
        action=action, reason=reason, recommended_invoice_ids=rec.candidate_invoice_ids
        if rec else None, model_version=rec.model_version if rec else None,
        engine=rec.engine if rec else None,
        features=(rec.factors or {}).get("features") if rec else None)
    session.add(decision)
    session.flush()
    return decision


def reject(session: Session, organization_id: UUID, transaction_id: UUID,
           recommendation_id: UUID, actor_id: UUID, reason: str) -> ReconciliationDecision:
    """The suggested match is wrong; the transaction stays open for manual review."""
    txn = get_transaction(session, organization_id, transaction_id, lock=True)
    rec = session.scalar(select(ReconciliationRecommendation).where(
        ReconciliationRecommendation.organization_id == organization_id,
        ReconciliationRecommendation.id == recommendation_id,
        ReconciliationRecommendation.transaction_id == txn.id))
    if rec is None or rec.status != "active":
        raise NotFound("Active recommendation not found for this transaction")
    rec.status = "rejected"
    if txn.status == "recommended":
        txn.status = "unmatched"
    decision = _record(session, txn, actor_id, "rejected", reason, rec)
    audit(session, organization_id, "reconciliation.rejected", "bank_transaction", txn.id,
          actor_id=actor_id, after={"recommendation_id": str(rec.id), "reason": reason})
    return decision


def mark_no_match(session: Session, organization_id: UUID, transaction_id: UUID,
                  actor_id: UUID, reason: str) -> ReconciliationDecision:
    """Accountant decides the credit is not an invoice payment (kept, labelled, reopenable)."""
    txn = get_transaction(session, organization_id, transaction_id, lock=True)
    if txn.status not in ("unmatched", "recommended"):
        raise Conflict("Only unmatched transactions can be marked as no match")
    rec = latest_recommendation(session, organization_id, txn.id)
    rec = rec if rec is not None and rec.status == "active" else None
    if rec is not None:
        rec.status = "rejected"
    txn.status = "ignored"
    txn.reviewed_by = actor_id
    txn.review_note = reason[:500]
    decision = _record(session, txn, actor_id, "no_match", reason, rec)
    audit(session, organization_id, "reconciliation.no_match", "bank_transaction", txn.id,
          actor_id=actor_id, after={"reason": reason})
    return decision


def reopen(session: Session, organization_id: UUID, transaction_id: UUID, actor_id: UUID,
           reason: str) -> BankTransaction:
    txn = get_transaction(session, organization_id, transaction_id, lock=True)
    if txn.status != "ignored" or txn.classification == "debit":
        raise Conflict("Only ignored credits can be reopened")
    if txn.classification in ("gateway_settlement", "cash_deposit") and (
            linked_settlement_payments(session, txn) or _deposit_for(session, txn)):
        raise Conflict("Transaction is linked; unlink it first")
    txn.status = "unmatched"
    txn.review_note = reason[:500]
    audit(session, organization_id, "bank_transaction.reopened", "bank_transaction", txn.id,
          actor_id=actor_id, after={"reason": reason})
    return txn


def reverse(session: Session, organization_id: UUID, transaction_id: UUID, actor_id: UUID,
            reason: str) -> ReconciliationDecision:
    """Undo a confirmed match: allocations reversed, payment cancelled, credit reopened."""
    txn = get_transaction(session, organization_id, transaction_id, lock=True)
    payment = payment_for(session, txn)
    if payment is None:
        raise Conflict("Transaction has no confirmed match to reverse")
    if payment.verification_source != "bank_statement":
        raise Conflict("This payment was not created from the bank statement; reverse it at "
                       "its source")
    payment_id = payment.id
    cancel_payment(session, organization_id, payment, reason, actor_id)
    for submission in session.scalars(select(ExternalPaymentSubmission).where(
            ExternalPaymentSubmission.organization_id == organization_id,
            ExternalPaymentSubmission.payment_id == payment_id)):
        submission.status = "pending"
        submission.payment_id = None
        submission.bank_transaction_id = None
        submission.review_note = f"Verification reversed: {reason}"[:500]
    txn.status = "unmatched"
    decision = _record(session, txn, actor_id, "reversed", reason, payment_id=payment_id)
    audit(session, organization_id, "reconciliation.reversed", "bank_transaction", txn.id,
          actor_id=actor_id, after={"payment_id": str(payment_id), "reason": reason})
    return decision


CLASSIFICATIONS = ("customer_receipt", "gateway_settlement", "cash_deposit", "other")


def reclassify(session: Session, organization_id: UUID, transaction_id: UUID,
               classification: str, actor_id: UUID, reason: str) -> BankTransaction:
    txn = get_transaction(session, organization_id, transaction_id, lock=True)
    if txn.direction != "credit" or classification not in CLASSIFICATIONS:
        raise BadRequest("Only credits can be reclassified, to a credit classification")
    if payment_for(session, txn) or linked_settlement_payments(session, txn) \
            or _deposit_for(session, txn):
        raise Conflict("Transaction is linked; reverse or unlink it first")
    before = {"classification": txn.classification, "status": txn.status}
    txn.classification = classification
    txn.status = "ignored" if classification == "other" else "unmatched"
    for rec in session.scalars(select(ReconciliationRecommendation).where(
            ReconciliationRecommendation.organization_id == organization_id,
            ReconciliationRecommendation.transaction_id == txn.id,
            ReconciliationRecommendation.status == "active")):
        rec.status = "superseded"
    audit(session, organization_id, "bank_transaction.reclassified", "bank_transaction",
          txn.id, actor_id=actor_id, before=before,
          after={"classification": classification, "status": txn.status, "reason": reason})
    return txn


# -- gateway settlements --------------------------------------------------------------------

def linked_settlement_payments(session: Session, txn: BankTransaction) -> list[Payment]:
    return list(session.scalars(select(Payment).where(
        Payment.organization_id == txn.organization_id,
        Payment.settlement_transaction_id == txn.id)))


def _deposit_for(session: Session, txn: BankTransaction):
    from app.models import CashDeposit
    return session.scalar(select(CashDeposit).where(
        CashDeposit.organization_id == txn.organization_id,
        CashDeposit.bank_transaction_id == txn.id, CashDeposit.status == "matched"))


def link_gateway_settlement(session: Session, organization_id: UUID, transaction_id: UUID,
                            payment_ids: list[UUID], actor_id: UUID,
                            note: str | None = None) -> list[Payment]:
    """Mark captured Razorpay payments as settled by this bank credit.

    The credit is the gateway paying out money already booked as customer payments when
    captured, so it is linked, never booked as income. The credit may be smaller than the
    gross (fees, refunds) but never larger.
    """
    txn = get_transaction(session, organization_id, transaction_id, lock=True)
    if txn.classification != "gateway_settlement" or txn.direction != "credit":
        raise Conflict("Transaction is not classified as a gateway settlement")
    if txn.status not in ("unmatched", "recommended"):
        raise Conflict("Settlement is already linked")
    if not payment_ids or len(set(payment_ids)) != len(payment_ids):
        raise BadRequest("Provide distinct Razorpay payment ids")
    payments = list(session.scalars(select(Payment).where(
        Payment.organization_id == organization_id, Payment.id.in_(payment_ids))
        .order_by(Payment.id).with_for_update()))
    if len(payments) != len(payment_ids):
        raise BadRequest("Payment not found in organization")
    for payment in payments:
        if payment.provider != "razorpay" or payment.status not in ("confirmed", "refunded"):
            raise Conflict("Only captured Razorpay payments can be settled")
        if payment.settlement_status != "unsettled" or payment.settlement_transaction_id:
            raise Conflict("A payment is already settled")
    net = sum(p.amount_paise - p.refunded_paise for p in payments)
    if txn.amount_paise > net:
        raise Conflict("Settlement credit exceeds the selected payments' net amount")
    for payment in payments:
        payment.settlement_status = "settled"
        payment.settled_at = txn.booked_at
        payment.settlement_transaction_id = txn.id
    txn.status = "confirmed"
    txn.reviewed_by = actor_id
    txn.review_note = (note or "Gateway settlement linked")[:500]
    session.flush()
    audit(session, organization_id, "gateway_settlement.linked", "bank_transaction", txn.id,
          actor_id=actor_id, after={"payment_ids": [str(p.id) for p in payments],
                                    "settled_paise": txn.amount_paise, "gross_net_paise": net,
                                    "fees_or_deductions_paise": net - txn.amount_paise})
    return payments


# -- feedback for retraining ----------------------------------------------------------------

def feedback(session: Session, organization_id: UUID, *, since=None, limit: int = 500) -> list[dict]:
    query = select(ReconciliationDecision).where(
        ReconciliationDecision.organization_id == organization_id)
    if since is not None:
        query = query.where(ReconciliationDecision.created_at > since)
    rows = session.scalars(query.order_by(ReconciliationDecision.created_at).limit(limit))
    return [{"decision_id": str(d.id), "transaction_id": str(d.transaction_id),
             "recommendation_id": str(d.recommendation_id) if d.recommendation_id else None,
             "label": d.action, "allocations": d.allocations,
             "recommended_invoice_ids": d.recommended_invoice_ids,
             "model_version": d.model_version, "engine": d.engine, "features": d.features,
             "created_at": d.created_at.isoformat()} for d in rows]


def summary(session: Session, organization_id: UUID) -> dict:
    rows = session.execute(select(BankTransaction.classification, BankTransaction.status,
                                  func.count(), func.coalesce(func.sum(
                                      BankTransaction.amount_paise), 0))
                           .where(BankTransaction.organization_id == organization_id)
                           .group_by(BankTransaction.classification, BankTransaction.status))
    return {"by_classification_status": [
        {"classification": c, "status": s, "count": n, "amount_paise": int(a)}
        for c, s, n, a in rows]}
