"""Physical cash, cheques and cash deposits.

Cash
  record (pending, no balance effect) -> approve by a finance user who is neither the
  recorder nor the receiving employee -> confirmed payment, cash ledger +amount, allocations
  through the locked allocation service, immutable receipt. Reversal keeps every row.
Cheques
  record (pending) -> clear only against an imported bank credit of the same amount
  (the bank credit is consumed, so it can never be booked twice) -> confirmed + allocated.
  A bounced or returned cheque is cancelled.
Deposits
  Moving physical cash into a bank account is an internal transfer: the cash ledger goes
  down, and the matching bank credit is linked to the deposit, never booked as income.

The cash ledger only describes physical cash on hand; bank balances come from statements.
"""

import hashlib
from uuid import UUID

from sqlalchemy import func, select, text
from sqlalchemy.orm import Session

from app.core import roles
from app.models import BankTransaction, CashDeposit, CashLedgerEntry, Membership, Payment
from app.services import reconciliation
from app.services.audit import audit
from app.services.bank_import import normalize_reference
from app.services.common import BadRequest, Conflict, Forbidden, NotFound, business_today, now
from app.services.payment_safety import (
    AllocationLine,
    allocate_lines,
    allocated_total,
    cancel_payment,
    ensure_reference_unused,
    validate_plan,
)
from app.services.receipts import ensure_receipt
from app.services.transitions import require_transition


def _lock_cash(session: Session, organization_id: UUID) -> None:
    """Serialize cash-on-hand changes per organization for the rest of the transaction."""
    key = int.from_bytes(hashlib.sha256(f"cash:{organization_id}".encode()).digest()[:8],
                         "big", signed=True)
    session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": key})


def cash_on_hand(session: Session, organization_id: UUID) -> int:
    return int(session.scalar(select(func.coalesce(func.sum(CashLedgerEntry.amount_paise), 0))
                              .where(CashLedgerEntry.organization_id == organization_id)))


def _member(session: Session, organization_id: UUID, user_id: UUID) -> Membership:
    membership = session.scalar(select(Membership).where(
        Membership.organization_id == organization_id, Membership.user_id == user_id,
        Membership.is_active.is_(True)))
    if membership is None:
        raise BadRequest("Receiving employee is not an active member of the organization")
    return membership


def _plan_json(lines: list[AllocationLine]) -> list[dict]:
    return [{"invoice_id": str(line.invoice_id), "amount_paise": line.amount_paise}
            for line in lines]


def _plan(payment: Payment) -> list[AllocationLine]:
    return [AllocationLine(**row) for row in (payment.allocation_plan or [])]


def get_payment(session: Session, organization_id: UUID, payment_id: UUID, method: str, *,
                lock: bool = False) -> Payment:
    query = select(Payment).where(Payment.organization_id == organization_id,
                                  Payment.id == payment_id, Payment.method == method)
    if lock:
        query = query.with_for_update()
    payment = session.scalar(query)
    if payment is None:
        raise NotFound(f"{method.title()} payment not found")
    return payment


def _validate_received_on(received_on) -> None:
    if received_on > business_today():
        raise BadRequest("Received date cannot be in the future")


# -- cash -----------------------------------------------------------------------------------

def record_cash(session: Session, organization_id: UUID, *, customer_id: UUID,
                amount_paise: int, received_on, received_by: UUID, voucher_number: str,
                allocations: list[AllocationLine], recorded_by: UUID,
                note: str | None = None) -> Payment:
    _validate_received_on(received_on)
    _member(session, organization_id, received_by)
    voucher = normalize_reference(voucher_number)
    if not voucher:
        raise BadRequest("A cash receipt voucher number is required")
    reference = f"CASH-{voucher}"
    lines = validate_plan(session, organization_id, customer_id, allocations, amount_paise)
    ensure_reference_unused(session, organization_id, reference)
    payment = Payment(organization_id=organization_id, customer_id=customer_id,
                      amount_paise=amount_paise, status="pending", method="cash",
                      external_reference=reference, received_on=received_on,
                      received_by=received_by, recorded_by=recorded_by,
                      allocation_plan=_plan_json(lines), verification_source="cash_approval",
                      review_reason=note[:300] if note else None)
    session.add(payment)
    session.flush()
    audit(session, organization_id, "cash_payment.recorded", "payment", payment.id,
          actor_id=recorded_by, after={"amount_paise": amount_paise,
                                       "customer_id": str(customer_id),
                                       "received_by": str(received_by), "voucher": voucher,
                                       "allocation_plan": payment.allocation_plan})
    return payment


def approve_cash(session: Session, organization_id: UUID, payment_id: UUID, *,
                 approver_id: UUID, approver_role: str,
                 allocations: list[AllocationLine] | None = None) -> Payment:
    if approver_role not in roles.FINANCE:
        raise Forbidden("Only finance roles may approve cash")
    _lock_cash(session, organization_id)
    payment = get_payment(session, organization_id, payment_id, "cash", lock=True)
    if payment.status != "pending":
        raise Conflict("Cash payment is not pending approval")
    if approver_id in (payment.recorded_by, payment.received_by):
        raise Forbidden("Cash must be approved by someone other than the recorder or receiver")
    lines = allocations if allocations is not None else _plan(payment)
    lines = validate_plan(session, organization_id, payment.customer_id, lines,
                          payment.amount_paise)
    require_transition("payment", payment.status, "confirmed")
    payment.status = "confirmed"
    payment.approved_by = approver_id
    payment.approved_at = now()
    payment.captured_at = now()
    payment.allocation_plan = _plan_json(lines)
    session.add(CashLedgerEntry(organization_id=organization_id, amount_paise=payment.amount_paise,
                                source_type="cash_payment", source_id=payment.id,
                                entry_date=payment.received_on, created_by=approver_id,
                                description=f"Cash received {payment.external_reference}"))
    session.flush()
    allocate_lines(session, organization_id, payment, lines, approver_id)
    unapplied = payment.amount_paise - allocated_total(session, organization_id, payment.id)
    payment.requires_review = unapplied > 0
    payment.review_reason = (f"Unapplied {unapplied} paise awaiting allocation"
                             if unapplied else None)
    receipt = ensure_receipt(session, payment)
    audit(session, organization_id, "cash_payment.approved", "payment", payment.id,
          actor_id=approver_id, after={"status": "confirmed", "receipt": receipt.receipt_number,
                                       "unapplied_paise": unapplied})
    return payment


def reject_pending(session: Session, organization_id: UUID, payment_id: UUID, method: str,
                   actor_id: UUID, reason: str) -> Payment:
    payment = get_payment(session, organization_id, payment_id, method, lock=True)
    if payment.status != "pending":
        raise Conflict("Only pending payments can be rejected")
    require_transition("payment", payment.status, "cancelled")
    payment.status = "cancelled"
    payment.cancelled_at = now()
    payment.cancel_reason = reason[:500]
    audit(session, organization_id, f"{method}_payment.rejected", "payment", payment.id,
          actor_id=actor_id, after={"reason": reason})
    return payment


def reverse_cash(session: Session, organization_id: UUID, payment_id: UUID, actor_id: UUID,
                 reason: str) -> Payment:
    """Correct a cash payment approved in error. Cash on hand may never go negative."""
    _lock_cash(session, organization_id)
    payment = get_payment(session, organization_id, payment_id, "cash", lock=True)
    if payment.status != "confirmed":
        raise Conflict("Only approved cash payments can be reversed")
    if cash_on_hand(session, organization_id) < payment.amount_paise:
        raise Conflict("Cash on hand is lower than this payment; reverse the deposit first")
    cancel_payment(session, organization_id, payment, reason, actor_id)
    session.add(CashLedgerEntry(organization_id=organization_id,
                                amount_paise=-payment.amount_paise,
                                source_type="cash_payment_reversal", source_id=payment.id,
                                entry_date=business_today(), created_by=actor_id,
                                description=f"Reversal of {payment.external_reference}"))
    session.flush()
    return payment


# -- cheques --------------------------------------------------------------------------------

def record_cheque(session: Session, organization_id: UUID, *, customer_id: UUID,
                  amount_paise: int, cheque_number: str, bank_name: str, cheque_date,
                  received_on, received_by: UUID, allocations: list[AllocationLine],
                  recorded_by: UUID) -> Payment:
    _validate_received_on(received_on)
    _member(session, organization_id, received_by)
    number = normalize_reference(cheque_number)
    if not number or not number.isdigit() or not 6 <= len(number) <= 10:
        raise BadRequest("Cheque number must be 6 to 10 digits")
    bank_key = normalize_reference(bank_name)
    if not bank_key:
        raise BadRequest("Drawee bank is required")
    reference = f"CHQ-{bank_key[:40]}-{number}"
    lines = validate_plan(session, organization_id, customer_id, allocations, amount_paise)
    ensure_reference_unused(session, organization_id, reference)
    payment = Payment(organization_id=organization_id, customer_id=customer_id,
                      amount_paise=amount_paise, status="pending", method="cheque",
                      external_reference=reference, instrument_number=number,
                      instrument_bank=bank_name.strip()[:100], instrument_date=cheque_date,
                      received_on=received_on, received_by=received_by,
                      recorded_by=recorded_by, allocation_plan=_plan_json(lines))
    session.add(payment)
    session.flush()
    audit(session, organization_id, "cheque_payment.recorded", "payment", payment.id,
          actor_id=recorded_by, after={"amount_paise": amount_paise, "cheque": number,
                                       "bank": bank_name, "allocation_plan":
                                       payment.allocation_plan})
    return payment


def clear_cheque(session: Session, organization_id: UUID, payment_id: UUID, *,
                 bank_transaction_id: UUID, actor_id: UUID,
                 allocations: list[AllocationLine] | None = None) -> Payment:
    """Clearance is proven by the bank credit; until then the cheque has no balance effect."""
    payment = get_payment(session, organization_id, payment_id, "cheque", lock=True)
    if payment.status != "pending":
        raise Conflict("Cheque is not pending clearance")
    txn = reconciliation.get_transaction(session, organization_id, bank_transaction_id,
                                         lock=True)
    if txn.direction != "credit" or txn.classification != "customer_receipt" \
            or txn.status not in ("unmatched", "recommended"):
        raise Conflict("Bank credit is not an open customer receipt")
    if reconciliation.payment_for(session, txn) is not None:
        raise Conflict("Bank credit is already booked")
    if txn.amount_paise != payment.amount_paise:
        raise Conflict("Bank credit amount differs from the cheque amount")
    lines = allocations if allocations is not None else _plan(payment)
    lines = validate_plan(session, organization_id, payment.customer_id, lines,
                          payment.amount_paise)
    require_transition("payment", payment.status, "confirmed")
    payment.status = "confirmed"
    payment.cleared_at = now()
    payment.captured_at = txn.booked_at
    payment.approved_by = actor_id
    payment.approved_at = now()
    payment.bank_transaction_id = txn.id
    payment.verification_source = "bank_statement"
    session.flush()
    allocate_lines(session, organization_id, payment, lines, actor_id)
    unapplied = payment.amount_paise - allocated_total(session, organization_id, payment.id)
    payment.requires_review = unapplied > 0
    payment.review_reason = (f"Unapplied {unapplied} paise awaiting allocation"
                             if unapplied else None)
    txn.status = "confirmed" if unapplied == 0 else "partially_matched"
    from app.models import ReconciliationDecision
    session.add(ReconciliationDecision(
        organization_id=organization_id, transaction_id=txn.id, payment_id=payment.id,
        actor_id=actor_id, action="corrected", reason="Cheque clearance",
        allocations=_plan_json(lines)))
    ensure_receipt(session, payment)
    audit(session, organization_id, "cheque_payment.cleared", "payment", payment.id,
          actor_id=actor_id, after={"bank_transaction_id": str(txn.id),
                                    "unapplied_paise": unapplied})
    return payment


def bounce_cheque(session: Session, organization_id: UUID, payment_id: UUID, actor_id: UUID,
                  reason: str) -> Payment:
    return reject_pending(session, organization_id, payment_id, "cheque", actor_id,
                          f"Cheque returned: {reason}")


# -- deposits -------------------------------------------------------------------------------

def record_deposit(session: Session, organization_id: UUID, *, amount_paise: int,
                   deposited_on, reference: str, account_identifier: str, actor_id: UUID,
                   note: str | None = None) -> CashDeposit:
    _validate_received_on(deposited_on)
    slip = normalize_reference(reference)
    if not slip:
        raise BadRequest("Deposit slip reference is required")
    _lock_cash(session, organization_id)
    if session.scalar(select(CashDeposit.id).where(CashDeposit.organization_id == organization_id,
                                                   CashDeposit.reference == slip)):
        raise Conflict("This deposit slip is already recorded")
    if amount_paise > cash_on_hand(session, organization_id):
        raise Conflict("Deposit exceeds recorded cash on hand")
    deposit = CashDeposit(organization_id=organization_id, amount_paise=amount_paise,
                          deposited_on=deposited_on, deposited_by=actor_id, reference=slip,
                          account_identifier=(account_identifier or "").strip()[:64],
                          note=note)
    session.add(deposit)
    session.flush()
    session.add(CashLedgerEntry(organization_id=organization_id, amount_paise=-amount_paise,
                                source_type="cash_deposit", source_id=deposit.id,
                                entry_date=deposited_on, created_by=actor_id,
                                description=f"Cash deposited to bank, slip {slip}"))
    session.flush()
    audit(session, organization_id, "cash_deposit.recorded", "cash_deposit", deposit.id,
          actor_id=actor_id, after={"amount_paise": amount_paise, "slip": slip})
    return deposit


def _deposit(session: Session, organization_id: UUID, deposit_id: UUID) -> CashDeposit:
    deposit = session.scalar(select(CashDeposit).where(
        CashDeposit.organization_id == organization_id, CashDeposit.id == deposit_id)
        .with_for_update())
    if deposit is None:
        raise NotFound("Cash deposit not found")
    return deposit


def match_deposit(session: Session, organization_id: UUID, deposit_id: UUID,
                  bank_transaction_id: UUID, actor_id: UUID) -> CashDeposit:
    """Link the bank credit to the deposit: an internal transfer, so never customer income."""
    deposit = _deposit(session, organization_id, deposit_id)
    if deposit.status != "recorded":
        raise Conflict("Deposit is not awaiting a bank match")
    txn = reconciliation.get_transaction(session, organization_id, bank_transaction_id,
                                         lock=True)
    if txn.direction != "credit" or txn.status not in ("unmatched", "recommended") \
            or txn.classification not in ("cash_deposit", "customer_receipt"):
        raise Conflict("Bank credit is not available for a cash deposit")
    if reconciliation.payment_for(session, txn) is not None:
        raise Conflict("Bank credit is already booked as a payment")
    if txn.amount_paise != deposit.amount_paise:
        raise Conflict("Bank credit amount differs from the deposit")
    before = {"classification": txn.classification, "status": txn.status}
    txn.classification = "cash_deposit"
    txn.status = "confirmed"
    txn.reviewed_by = actor_id
    txn.review_note = f"Cash deposit {deposit.reference}"
    deposit.status = "matched"
    deposit.bank_transaction_id = txn.id
    session.flush()
    audit(session, organization_id, "cash_deposit.matched", "cash_deposit", deposit.id,
          actor_id=actor_id, before=before, after={"bank_transaction_id": str(txn.id)})
    return deposit


def reverse_deposit(session: Session, organization_id: UUID, deposit_id: UUID,
                    actor_id: UUID, reason: str) -> CashDeposit:
    _lock_cash(session, organization_id)
    deposit = _deposit(session, organization_id, deposit_id)
    if deposit.status != "recorded":
        raise Conflict("Only unmatched deposits can be reversed")
    deposit.status = "reversed"
    deposit.reversed_at = now()
    session.add(CashLedgerEntry(organization_id=organization_id, amount_paise=deposit.amount_paise,
                                source_type="cash_deposit_reversal", source_id=deposit.id,
                                entry_date=business_today(), created_by=actor_id,
                                description=f"Deposit {deposit.reference} reversed: "
                                            f"{reason}"[:500]))
    session.flush()
    audit(session, organization_id, "cash_deposit.reversed", "cash_deposit", deposit.id,
          actor_id=actor_id, after={"reason": reason})
    return deposit


def cash_position(session: Session, organization_id: UUID) -> dict:
    in_transit = int(session.scalar(select(func.coalesce(func.sum(CashDeposit.amount_paise), 0))
                                    .where(CashDeposit.organization_id == organization_id,
                                           CashDeposit.status == "recorded")))
    pending_cash = int(session.scalar(select(func.coalesce(func.sum(Payment.amount_paise), 0))
                                      .where(Payment.organization_id == organization_id,
                                             Payment.method == "cash",
                                             Payment.status == "pending")))
    pending_cheques = int(session.scalar(select(func.coalesce(func.sum(Payment.amount_paise), 0))
                                         .where(Payment.organization_id == organization_id,
                                                Payment.method == "cheque",
                                                Payment.status == "pending")))
    unmatched_deposits = int(session.scalar(select(func.count()).select_from(BankTransaction)
                                            .where(BankTransaction.organization_id
                                                   == organization_id,
                                                   BankTransaction.classification
                                                   == "cash_deposit",
                                                   BankTransaction.status == "unmatched")))
    return {"cash_on_hand_paise": cash_on_hand(session, organization_id),
            "deposits_in_transit_paise": in_transit,
            "pending_cash_approval_paise": pending_cash,
            "cheques_awaiting_clearance_paise": pending_cheques,
            "unmatched_bank_cash_deposits": unmatched_deposits, "currency": "INR"}
