"""Cash positions with explicit sources and dates.

Rules that prevent double counting:
- Bank cash = latest verified bank balance snapshot + imported bank transactions booked after
  it. Payments (bank, UPI, settled Razorpay) are never added: the statement already shows them.
- Physical cash = latest cash count + cash ledger entries after it + confirmed cash payments
  after it that have no ledger entry of their own (any ledger row whose source_id is the
  payment id; Phase 5 writes these as source_type 'cash_payment').
  A cash deposit is recorded in the ledger as a negative 'cash_deposit' entry and arrives in
  bank cash through the statement, so it moves between positions rather than doubling.
- Unsettled gateway funds = confirmed Razorpay payments not yet settled, net of refunds, and
  not already matched to a bank transaction by a reconciliation decision. Never bank cash.
"""

from dataclasses import dataclass, field
from datetime import datetime
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import (
    BankTransaction,
    CashBalanceSnapshot,
    CashDeposit,
    CashLedgerEntry,
    Payment,
    ReconciliationDecision,
)


@dataclass
class Position:
    kind: str
    amount_paise: int = 0
    available: bool = False
    as_of: datetime | None = None
    sources: list[str] = field(default_factory=list)
    accounts: list[dict] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    def as_dict(self) -> dict:
        return {"kind": self.kind, "amount_paise": self.amount_paise,
                "available": self.available, "as_of": self.as_of, "sources": self.sources,
                "accounts": self.accounts, "notes": self.notes}


def latest_snapshots(session: Session, organization_id: UUID, kind: str,
                     at: datetime) -> list[CashBalanceSnapshot]:
    """Latest snapshot at or before `at` for each account label of this kind."""
    rows = session.scalars(select(CashBalanceSnapshot)
                           .where(CashBalanceSnapshot.organization_id == organization_id,
                                  CashBalanceSnapshot.kind == kind,
                                  CashBalanceSnapshot.as_of <= at)
                           .order_by(CashBalanceSnapshot.account_label,
                                     CashBalanceSnapshot.as_of.desc(),
                                     CashBalanceSnapshot.created_at.desc())
                           .distinct(CashBalanceSnapshot.account_label))
    return list(rows)


def _account(snapshot: CashBalanceSnapshot, movements: int, count: int,
             latest: datetime | None, attributed: bool) -> dict:
    return {"account_label": snapshot.account_label, "snapshot_id": snapshot.id,
            "snapshot_balance_paise": snapshot.balance_paise, "snapshot_as_of": snapshot.as_of,
            "snapshot_source": snapshot.source, "movements_since_paise": movements,
            "movement_count": count, "latest_movement_at": latest,
            "movements_attributed": attributed,
            "balance_paise": snapshot.balance_paise + movements}


def bank_cash(session: Session, organization_id: UUID, at: datetime) -> Position:
    position = Position(kind="bank")
    snapshots = latest_snapshots(session, organization_id, "bank", at)
    if not snapshots:
        position.notes.append("No verified bank balance has been recorded; bank cash is "
                              "unknown and treated as zero in projections.")
        return position
    position.available = True
    position.sources.append("cash_balance_snapshots")
    # Bank transactions carry no account identifier yet, so movements can only be attributed
    # when the organization tracks a single bank account.
    attribute = len(snapshots) == 1
    for snapshot in snapshots:
        movements, count, latest = 0, 0, None
        if attribute:
            movements, count, latest = session.execute(
                select(func.coalesce(func.sum(BankTransaction.amount_paise), 0),
                       func.count(BankTransaction.id), func.max(BankTransaction.booked_at))
                .where(BankTransaction.organization_id == organization_id,
                       BankTransaction.booked_at > snapshot.as_of,
                       BankTransaction.booked_at <= at)).one()
            movements, count = int(movements), int(count)
            if count:
                position.sources.append("bank_transactions")
        position.accounts.append(_account(snapshot, movements, count, latest, attribute))
        position.amount_paise += snapshot.balance_paise + movements
        stamp = max(filter(None, (snapshot.as_of, latest)))
        position.as_of = stamp if position.as_of is None else min(position.as_of, stamp)
    if not attribute:
        position.notes.append("Several bank accounts are tracked; statement movements cannot "
                              "be attributed to an account, so only the verified snapshots "
                              "are used.")
    position.sources = sorted(set(position.sources))
    return position


def physical_cash(session: Session, organization_id: UUID, at: datetime) -> Position:
    position = Position(kind="physical_cash")
    snapshots = latest_snapshots(session, organization_id, "physical_cash", at)
    if not snapshots:
        position.notes.append("No cash count has been recorded; physical cash is unknown and "
                              "treated as zero in projections.")
        return position
    position.available = True
    position.sources.append("cash_balance_snapshots")
    attribute = len(snapshots) == 1
    for snapshot in snapshots:
        movements, count, latest = 0, 0, None
        if attribute:
            ledger_sum, ledger_count, ledger_latest = session.execute(
                select(func.coalesce(func.sum(CashLedgerEntry.amount_paise), 0),
                       func.count(CashLedgerEntry.id), func.max(CashLedgerEntry.created_at))
                .where(CashLedgerEntry.organization_id == organization_id,
                       CashLedgerEntry.created_at > snapshot.as_of,
                       CashLedgerEntry.created_at <= at)).one()
            ledgered = select(CashLedgerEntry.source_id).where(
                CashLedgerEntry.organization_id == organization_id)
            pay_sum, pay_count, pay_latest = session.execute(
                select(func.coalesce(func.sum(Payment.amount_paise - Payment.refunded_paise), 0),
                       func.count(Payment.id), func.max(Payment.created_at))
                .where(Payment.organization_id == organization_id, Payment.method == "cash",
                       Payment.status == "confirmed", Payment.created_at > snapshot.as_of,
                       Payment.created_at <= at, Payment.id.not_in(ledgered))).one()
            movements = int(ledger_sum) + int(pay_sum)
            count = int(ledger_count) + int(pay_count)
            latest = max(filter(None, (ledger_latest, pay_latest)), default=None)
            if ledger_count:
                position.sources.append("cash_ledger")
            if pay_count:
                position.sources.append("payments")
        position.accounts.append(_account(snapshot, movements, count, latest, attribute))
        position.amount_paise += snapshot.balance_paise + movements
        stamp = max(filter(None, (snapshot.as_of, latest)))
        position.as_of = stamp if position.as_of is None else min(position.as_of, stamp)
    if not attribute:
        position.notes.append("Several cash boxes are tracked; only verified counts are used.")
    position.sources = sorted(set(position.sources))
    return position


def unsettled_gateway_payments(session: Session, organization_id: UUID) -> list[Payment]:
    matched = select(ReconciliationDecision.payment_id).where(
        ReconciliationDecision.organization_id == organization_id,
        ReconciliationDecision.payment_id.is_not(None),
        ReconciliationDecision.action.in_(("confirmed", "corrected")))
    return list(session.scalars(
        select(Payment).where(Payment.organization_id == organization_id,
                              Payment.method == "razorpay", Payment.status == "confirmed",
                              Payment.settlement_status == "unsettled",
                              Payment.amount_paise > Payment.refunded_paise,
                              Payment.id.not_in(matched))
        .order_by(Payment.captured_at.asc().nulls_last(), Payment.created_at)))


def unsettled_gateway(session: Session, organization_id: UUID) -> Position:
    payments = unsettled_gateway_payments(session, organization_id)
    position = Position(kind="unsettled_gateway", available=True, sources=["payments"])
    position.amount_paise = sum(p.amount_paise - p.refunded_paise for p in payments)
    stamps = [p.captured_at or p.created_at for p in payments]
    position.as_of = max(stamps) if stamps else None
    position.accounts = [{"payment_id": p.id, "amount_paise": p.amount_paise - p.refunded_paise,
                          "captured_at": p.captured_at, "provider": p.provider}
                         for p in payments]
    position.notes.append("Captured Razorpay funds awaiting settlement; not bank cash until "
                          "the settlement reaches the bank statement.")
    return position


def deposits_in_transit(session: Session, organization_id: UUID) -> Position:
    """Phase 5 cash deposits recorded but not yet matched to a bank credit.

    Shown separately and not added to confirmed cash: the money has left physical cash but
    may already be inside a bank balance recorded after the deposit.
    """
    rows = list(session.scalars(select(CashDeposit).where(
        CashDeposit.organization_id == organization_id, CashDeposit.status == "recorded")
        .order_by(CashDeposit.deposited_on)))
    position = Position(kind="deposits_in_transit", available=True, sources=["cash_deposits"])
    position.amount_paise = sum(d.amount_paise for d in rows)
    position.as_of = max((d.created_at for d in rows), default=None)
    position.accounts = [{"deposit_id": d.id, "amount_paise": d.amount_paise,
                          "deposited_on": d.deposited_on, "reference": d.reference}
                         for d in rows]
    position.notes.append("Cash deposited but not yet matched to a bank statement credit; "
                          "not included in confirmed cash.")
    return position


def starting_cash(session: Session, organization_id: UUID, at: datetime) -> dict:
    bank = bank_cash(session, organization_id, at)
    cash = physical_cash(session, organization_id, at)
    return {"bank": bank, "physical_cash": cash,
            "confirmed_paise": bank.amount_paise + cash.amount_paise,
            "verified": bank.available or cash.available}
