"""Customer-reported payments made outside Razorpay (Google Pay, PhonePe, UPI, NEFT, RTGS,
IMPS, bank transfer, cheque).

A submission is a claim plus optional evidence (screenshot or receipt). It never changes an
invoice balance. An accountant verifies it against an imported bank credit; only then is a
confirmed payment booked (through the reconciliation service) and allocated.
"""

from datetime import timedelta
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import BankTransaction, ExternalPaymentSubmission, Invoice
from app.services import reconciliation
from app.services.allocations import outstanding_paise
from app.services.audit import audit
from app.services.bank_import import normalize_reference
from app.services.common import BadRequest, Conflict, NotFound, business_today, now
from app.services.payment_safety import AllocationLine, reference_in_use

MAX_PAYMENT_AGE_DAYS = 366
EVIDENCE_TYPES = {"application/pdf", "image/png", "image/jpeg"}


def submit(session: Session, organization_id: UUID, customer_id: UUID, *,
           invoice_id: UUID | None, method: str, amount_paise: int, paid_on, reference: str,
           payer_name: str | None, note: str | None, submitted_by_type: str,
           submitted_by_user_id: UUID | None = None,
           document_id: UUID | None = None) -> ExternalPaymentSubmission:
    today = business_today()
    if paid_on > today:
        raise BadRequest("Payment date cannot be in the future")
    if paid_on < today - timedelta(days=MAX_PAYMENT_AGE_DAYS):
        raise BadRequest("Payment date is too old to report here; contact the supplier")
    key = normalize_reference(reference)
    if not key or len(key) < 6:
        raise BadRequest("Enter the full transaction reference (UTR / UPI reference)")
    if invoice_id is not None:
        invoice = session.scalar(select(Invoice).where(
            Invoice.organization_id == organization_id, Invoice.id == invoice_id,
            Invoice.customer_id == customer_id, Invoice.kind == "receivable"))
        if invoice is None or invoice.status != "issued":
            raise NotFound("Invoice not found")
    live = session.scalar(select(ExternalPaymentSubmission).where(
        ExternalPaymentSubmission.organization_id == organization_id,
        ExternalPaymentSubmission.reference_key == key,
        ExternalPaymentSubmission.status.in_(("pending", "verified"))))
    if live is not None:
        raise Conflict("This transaction reference has already been reported")
    if reference_in_use(session, organization_id, reference) is not None:
        raise Conflict("A payment with this transaction reference is already recorded")
    submission = ExternalPaymentSubmission(
        organization_id=organization_id, customer_id=customer_id, invoice_id=invoice_id,
        method=method, amount_paise=amount_paise, paid_on=paid_on, reference=reference.strip(),
        reference_key=key, payer_name=(payer_name or None), note=note, document_id=document_id,
        status="pending", submitted_by_type=submitted_by_type,
        submitted_by_user_id=submitted_by_user_id)
    session.add(submission)
    session.flush()
    audit(session, organization_id, "external_payment.submitted", "external_payment_submission",
          submission.id, actor_id=submitted_by_user_id,
          after={"customer_id": str(customer_id), "invoice_id": str(invoice_id)
                 if invoice_id else None, "method": method, "amount_paise": amount_paise,
                 "reference": key, "submitted_by_type": submitted_by_type,
                 "document_id": str(document_id) if document_id else None})
    return submission


def get(session: Session, organization_id: UUID, submission_id: UUID, *,
        lock: bool = False) -> ExternalPaymentSubmission:
    query = select(ExternalPaymentSubmission).where(
        ExternalPaymentSubmission.organization_id == organization_id,
        ExternalPaymentSubmission.id == submission_id)
    if lock:
        query = query.with_for_update()
    submission = session.scalar(query)
    if submission is None:
        raise NotFound("Payment submission not found")
    return submission


def candidate_transactions(session: Session, submission: ExternalPaymentSubmission,
                           window_days: int = 5) -> list[tuple[BankTransaction, list[str]]]:
    """Open bank credits that could prove this claim: same reference, or same amount close
    to the reported date. Ranked: reference matches first."""
    org = submission.organization_id
    ref_key = submission.reference_key
    normalized = func.upper(func.regexp_replace(func.coalesce(BankTransaction.reference, ""),
                                                "[^A-Za-z0-9]", "", "g"))
    description = func.upper(func.regexp_replace(BankTransaction.description, "[^A-Za-z0-9]",
                                                 "", "g"))
    start = submission.paid_on - timedelta(days=window_days)
    end = submission.paid_on + timedelta(days=window_days)
    rows = session.scalars(select(BankTransaction).where(
        BankTransaction.organization_id == org, BankTransaction.direction == "credit",
        BankTransaction.classification == "customer_receipt",
        BankTransaction.status.in_(reconciliation.OPEN_STATUSES),
        (normalized == ref_key) | description.contains(ref_key)
        | ((BankTransaction.amount_paise == submission.amount_paise)
           & (func.date(BankTransaction.booked_at) >= start)
           & (func.date(BankTransaction.booked_at) <= end)))
        .order_by(BankTransaction.booked_at).limit(20)).all()
    ranked = []
    for txn in rows:
        reasons = []
        if normalize_reference(txn.reference) == ref_key \
                or ref_key in (normalize_reference(txn.description) or ""):
            reasons.append("reference_match")
        if txn.amount_paise == submission.amount_paise:
            reasons.append("amount_match")
        if abs((txn.booked_at.date() - submission.paid_on).days) <= window_days:
            reasons.append("date_within_window")
        ranked.append((txn, reasons))
    ranked.sort(key=lambda item: ("reference_match" not in item[1], -len(item[1])))
    return ranked


def verify(session: Session, organization_id: UUID, submission_id: UUID, *,
           bank_transaction_id: UUID, actor_id: UUID,
           allocations: list[AllocationLine] | None = None,
           acknowledge_differences: bool = False, note: str | None = None):
    """Verify actual receipt of funds against an imported bank credit, then book and allocate."""
    submission = get(session, organization_id, submission_id, lock=True)
    if submission.status != "pending":
        raise Conflict("Only pending submissions can be verified")
    txn = reconciliation.get_transaction(session, organization_id, bank_transaction_id)
    differences = []
    if txn.amount_paise != submission.amount_paise:
        differences.append("amount")
    if txn.reference and normalize_reference(txn.reference) != submission.reference_key \
            and submission.reference_key not in (normalize_reference(txn.description) or ""):
        differences.append("reference")
    if abs((txn.booked_at.date() - submission.paid_on).days) > 7:
        differences.append("date")
    if differences and not acknowledge_differences:
        raise Conflict("Bank credit differs from the report (" + ", ".join(differences)
                       + "); confirm with acknowledge_differences")
    other = session.scalar(select(ExternalPaymentSubmission).where(
        ExternalPaymentSubmission.organization_id == organization_id,
        ExternalPaymentSubmission.bank_transaction_id == txn.id,
        ExternalPaymentSubmission.status == "verified"))
    if other is not None:
        raise Conflict("This bank credit already verifies another submission")
    if allocations is None:
        allocations = []
        if submission.invoice_id is not None:
            due = outstanding_paise(session, organization_id, submission.invoice_id)
            amount = min(due, reconciliation.remaining_paise(session, txn))
            if amount > 0:
                allocations = [AllocationLine(invoice_id=submission.invoice_id,
                                              amount_paise=amount)]
    payment, decision = reconciliation.confirm(
        session, organization_id, txn.id, allocations=allocations, actor_id=actor_id,
        customer_id=submission.customer_id, acknowledge_ambiguity=True,
        reason=note or "Verified customer-reported payment", submission=submission)
    submission.status = "verified"
    submission.bank_transaction_id = txn.id
    submission.payment_id = payment.id
    submission.reviewed_by = actor_id
    submission.reviewed_at = now()
    submission.review_note = (note or None) and note[:500]
    session.flush()
    audit(session, organization_id, "external_payment.verified", "external_payment_submission",
          submission.id, actor_id=actor_id,
          after={"bank_transaction_id": str(txn.id), "payment_id": str(payment.id),
                 "differences_acknowledged": differences})
    return submission, payment, decision


def reject(session: Session, organization_id: UUID, submission_id: UUID, actor_id: UUID,
           reason: str) -> ExternalPaymentSubmission:
    submission = get(session, organization_id, submission_id, lock=True)
    if submission.status != "pending":
        raise Conflict("Only pending submissions can be rejected")
    submission.status = "rejected"
    submission.reviewed_by = actor_id
    submission.reviewed_at = now()
    submission.review_note = reason[:500]
    audit(session, organization_id, "external_payment.rejected", "external_payment_submission",
          submission.id, actor_id=actor_id, after={"reason": reason})
    return submission


def cancel_by_customer(session: Session, organization_id: UUID, customer_id: UUID,
                       submission_id: UUID) -> ExternalPaymentSubmission:
    submission = get(session, organization_id, submission_id, lock=True)
    if submission.customer_id != customer_id:
        raise NotFound("Payment submission not found")
    if submission.status != "pending":
        raise Conflict("Only pending submissions can be withdrawn")
    submission.status = "cancelled"
    audit(session, organization_id, "external_payment.withdrawn", "external_payment_submission",
          submission.id, after={"by": "customer"})
    return submission


def invoice_outstanding(session: Session, organization_id: UUID, invoice_id: UUID) -> int:
    return outstanding_paise(session, organization_id, invoice_id)
