"""Organization-scoped financial reports and CSV export."""

import csv
import io
from collections import defaultdict
from datetime import UTC, date, datetime, time, timedelta
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import (
    BankTransaction,
    Customer,
    InstalmentSchedule,
    Invoice,
    Payment,
    PaymentAgreement,
    PaymentAllocation,
    ReconciliationDecision,
)
from app.services.balances import unapplied_paise
from app.services.finance import positions
from app.services.finance.money import rupees
from app.services.finance.receivables import ageing, open_invoices

# Bank lines still awaiting a reconciliation decision ('partially_matched' arrives in Phase 5).
OPEN_BANK_STATUSES = ("unmatched", "recommended", "partially_matched")


def _customer_receipts(statement):
    """Phase 5 classifies bank lines; gateway settlements and cash deposits are not receipts."""
    classification = getattr(BankTransaction, "classification", None)
    if classification is None:
        return statement
    return statement.where(classification == "customer_receipt")


def day_bounds(date_from: date, date_to: date) -> tuple[datetime, datetime]:
    return (datetime.combine(date_from, time.min, tzinfo=UTC),
            datetime.combine(date_to + timedelta(days=1), time.min, tzinfo=UTC))


def receivables_ageing(session: Session, organization_id: UUID, as_of: date) -> dict:
    return {**ageing(open_invoices(session, organization_id, "receivable"), as_of),
            "kind": "receivable"}


def payables_ageing(session: Session, organization_id: UUID, as_of: date) -> dict:
    return {**ageing(open_invoices(session, organization_id, "payable"), as_of),
            "kind": "payable"}


def outstanding_invoices(session: Session, organization_id: UUID, kind: str, as_of: date,
                         overdue_only: bool = False, party_id: UUID | None = None) -> dict:
    rows = [i for i in open_invoices(session, organization_id, kind)
            if (not overdue_only or i.is_overdue(as_of))
            and (party_id is None or i.party_id == party_id)]
    return {"as_of": as_of, "kind": kind, "count": len(rows),
            "total_outstanding_paise": sum(r.outstanding_paise for r in rows),
            "overdue_paise": sum(r.outstanding_paise for r in rows if r.is_overdue(as_of)),
            "items": [r.as_dict(as_of) for r in rows]}


def verified_payments(session: Session, organization_id: UUID, date_from: date,
                      date_to: date) -> list[Payment]:
    low, high = day_bounds(date_from, date_to)
    stamp = func.coalesce(Payment.captured_at, Payment.created_at)
    return list(session.scalars(select(Payment).where(
        Payment.organization_id == organization_id,
        Payment.status.in_(("confirmed", "refunded")), stamp >= low, stamp < high)
        .order_by(stamp.desc(), Payment.id)))


def collections(session: Session, organization_id: UUID, date_from: date,
                date_to: date) -> dict:
    payments = verified_payments(session, organization_id, date_from, date_to)
    by_method: dict[str, dict] = defaultdict(lambda: {"count": 0, "received_paise": 0,
                                                     "refunded_paise": 0, "net_paise": 0})
    by_day: dict[date, int] = defaultdict(int)
    unapplied_total = 0
    for payment in payments:
        net = payment.amount_paise - payment.refunded_paise
        row = by_method[payment.method]
        row["count"] += 1
        row["received_paise"] += payment.amount_paise
        row["refunded_paise"] += payment.refunded_paise
        row["net_paise"] += net
        by_day[(payment.captured_at or payment.created_at).date()] += net
        unapplied_total += unapplied_paise(session, payment)
    low, high = day_bounds(date_from, date_to)
    allocated = int(session.scalar(
        select(func.coalesce(func.sum(PaymentAllocation.amount_paise), 0))
        .where(PaymentAllocation.organization_id == organization_id,
               PaymentAllocation.status == "active", PaymentAllocation.created_at >= low,
               PaymentAllocation.created_at < high)))
    days = [{"date": date_from + timedelta(days=i),
             "net_collected_paise": by_day.get(date_from + timedelta(days=i), 0)}
            for i in range((date_to - date_from).days + 1)]
    return {"date_from": date_from, "date_to": date_to, "payment_count": len(payments),
            "received_paise": sum(p.amount_paise for p in payments),
            "refunded_paise": sum(p.refunded_paise for p in payments),
            "net_collected_paise": sum(p.amount_paise - p.refunded_paise for p in payments),
            "allocated_to_invoices_paise": allocated, "unapplied_paise": unapplied_total,
            "by_method": [{"method": m, **v} for m, v in sorted(by_method.items())],
            "by_day": days,
            "note": "Verified payments only (confirmed or later refunded). Captured Razorpay "
                    "payments count as collected but are bank cash only once settled."}


def recent_verified_payments(session: Session, organization_id: UUID, date_from: date,
                             date_to: date, limit: int = 10) -> list[dict]:
    customers = dict(session.execute(select(Customer.id, Customer.name).where(
        Customer.organization_id == organization_id)).all())
    return [{"payment_id": p.id, "amount_paise": p.amount_paise,
             "refunded_paise": p.refunded_paise, "method": p.method,
             "customer_id": p.customer_id, "customer_name": customers.get(p.customer_id),
             "received_at": p.captured_at or p.created_at,
             "settlement_status": p.settlement_status,
             "verification_source": p.verification_source}
            for p in verified_payments(session, organization_id, date_from, date_to)[:limit]]


def reconciliation(session: Session, organization_id: UUID, date_from: date,
                   date_to: date) -> dict:
    low, high = day_bounds(date_from, date_to)
    statuses = {status: {"count": int(count), "amount_paise": int(amount)}
                for status, count, amount in session.execute(
                    select(BankTransaction.status, func.count(BankTransaction.id),
                           func.coalesce(func.sum(BankTransaction.amount_paise), 0))
                    .where(BankTransaction.organization_id == organization_id,
                           BankTransaction.booked_at >= low, BankTransaction.booked_at < high)
                    .group_by(BankTransaction.status))}
    for status in (*OPEN_BANK_STATUSES, "confirmed", "ignored"):
        statuses.setdefault(status, {"count": 0, "amount_paise": 0})
    unmatched_all = session.execute(_customer_receipts(
        select(func.count(BankTransaction.id),
               func.coalesce(func.sum(BankTransaction.amount_paise), 0))
        .where(BankTransaction.organization_id == organization_id,
               BankTransaction.status.in_(OPEN_BANK_STATUSES)))).one()
    decisions = dict(session.execute(
        select(ReconciliationDecision.action, func.count(ReconciliationDecision.id))
        .where(ReconciliationDecision.organization_id == organization_id,
               ReconciliationDecision.created_at >= low, ReconciliationDecision.created_at < high)
        .group_by(ReconciliationDecision.action)).all())
    review = session.scalar(select(func.count(Payment.id)).where(
        Payment.organization_id == organization_id, Payment.requires_review.is_(True))) or 0
    confirmed = session.scalars(select(Payment).where(
        Payment.organization_id == organization_id,
        Payment.status.in_(("confirmed", "refunded"))))
    unapplied = [(p, unapplied_paise(session, p)) for p in confirmed]
    unapplied = [(p, amount) for p, amount in unapplied if amount > 0]
    gateway = positions.unsettled_gateway(session, organization_id)
    return {"date_from": date_from, "date_to": date_to,
            "bank_transactions_by_status": [{"status": s, **v} for s, v in
                                            sorted(statuses.items())],
            "open_unmatched_count": int(unmatched_all[0]),
            "open_unmatched_amount_paise": int(unmatched_all[1]),
            "decisions_by_action": [{"action": a, "count": int(c)} for a, c in
                                    sorted(decisions.items())],
            "payments_requiring_review": int(review),
            "unapplied_payment_count": len(unapplied),
            "unapplied_paise": sum(a for _, a in unapplied),
            "unsettled_gateway_paise": gateway.amount_paise,
            "unsettled_gateway_count": len(gateway.accounts)}


def unmatched_transactions(session: Session, organization_id: UUID, limit: int = 10) -> dict:
    rows = list(session.scalars(_customer_receipts(select(BankTransaction).where(
        BankTransaction.organization_id == organization_id,
        BankTransaction.status.in_(OPEN_BANK_STATUSES)))
        .order_by(BankTransaction.booked_at.desc(), BankTransaction.id)))
    return {"count": len(rows), "amount_paise": sum(r.amount_paise for r in rows),
            "credits_paise": sum(r.amount_paise for r in rows if r.amount_paise > 0),
            "debits_paise": sum(-r.amount_paise for r in rows if r.amount_paise < 0),
            "items": [{"transaction_id": r.id, "booked_at": r.booked_at,
                       "amount_paise": r.amount_paise, "reference": r.reference,
                       "status": r.status} for r in rows[:limit]]}


def commitments(session: Session, organization_id: UUID, date_from: date, date_to: date,
                today: date) -> dict:
    rows = session.execute(
        select(InstalmentSchedule, PaymentAgreement.kind, Invoice.number, Customer.name,
               Customer.id)
        .join(PaymentAgreement,
              (PaymentAgreement.organization_id == InstalmentSchedule.organization_id)
              & (PaymentAgreement.id == InstalmentSchedule.agreement_id))
        .join(Invoice, (Invoice.organization_id == InstalmentSchedule.organization_id)
              & (Invoice.id == InstalmentSchedule.invoice_id))
        .join(Customer, (Customer.organization_id == Invoice.organization_id)
              & (Customer.id == Invoice.customer_id))
        .where(InstalmentSchedule.organization_id == organization_id,
               PaymentAgreement.status.in_(("accepted", "completed")),
               InstalmentSchedule.due_date >= date_from, InstalmentSchedule.due_date <= date_to)
        .order_by(InstalmentSchedule.due_date, InstalmentSchedule.sequence))
    items, totals = [], defaultdict(lambda: {"count": 0, "amount_paise": 0, "paid_paise": 0})
    for instalment, kind, number, customer_name, customer_id in rows:
        overdue = instalment.status in ("pending", "partially_paid") and \
            instalment.due_date < today
        status = "missed" if overdue else instalment.status
        items.append({"instalment_id": instalment.id, "agreement_id": instalment.agreement_id,
                      "agreement_kind": kind, "invoice_id": instalment.invoice_id,
                      "invoice_number": number, "customer_id": customer_id,
                      "customer_name": customer_name, "sequence": instalment.sequence,
                      "due_date": instalment.due_date, "amount_paise": instalment.amount_paise,
                      "paid_paise": instalment.paid_paise,
                      "remaining_paise": instalment.amount_paise - instalment.paid_paise,
                      "status": status, "recorded_status": instalment.status})
        bucket = totals[status]
        bucket["count"] += 1
        bucket["amount_paise"] += instalment.amount_paise
        bucket["paid_paise"] += instalment.paid_paise
    return {"date_from": date_from, "date_to": date_to, "count": len(items),
            "by_status": [{"status": s, **v} for s, v in sorted(totals.items())],
            "items": items}


def to_csv(rows: list[dict], columns: list[str]) -> str:
    """Integer paise columns get an exact rupee companion column; nothing is float."""
    out = io.StringIO()
    header = []
    for column in columns:
        header.append(column)
        if column.endswith("_paise"):
            header.append(column[:-6] + "_inr")
    writer = csv.writer(out)
    writer.writerow(header)
    for row in rows:
        values = []
        for column in columns:
            value = row.get(column)
            values.append("" if value is None else value)
            if column.endswith("_paise"):
                values.append(rupees(value) if isinstance(value, int) else "")
        writer.writerow(values)
    return out.getvalue()
