"""Builders for Phase 6 tests. Everything is created inside the rolled-back test session."""

from datetime import UTC, date, datetime, time, timedelta
from uuid import uuid4
from zoneinfo import ZoneInfo

from app.models import (
    BankStatementImport,
    BankTransaction,
    CashBalanceSnapshot,
    CashLedgerEntry,
    Customer,
    Dispute,
    FinancialDocument,
    FinancialObligation,
    InstalmentSchedule,
    Invoice,
    InvoiceItem,
    Payment,
    PaymentAgreement,
    Supplier,
)
from app.services.allocations import allocate_payment
from app.services.common import business_today

TODAY = business_today


def at(day: date, hour: int = 9) -> datetime:
    """A business-timezone moment on `day`, never in the future."""
    stamp = datetime.combine(day, time(hour), tzinfo=ZoneInfo("Asia/Kolkata"))
    return min(stamp, datetime.now(UTC) - timedelta(minutes=1))


def customer(session, org_id, name="Customer", gstin="29ABCDE1234F1Z5"):
    row = Customer(organization_id=org_id, name=name, email=f"{uuid4().hex}@example.test",
                   gstin=gstin)
    session.add(row)
    session.flush()
    return row


def supplier(session, org_id, name="Supplier"):
    row = Supplier(organization_id=org_id, name=name)
    session.add(row)
    session.flush()
    return row


def invoice(session, org_id, party, total, due, *, kind="receivable", status="issued",
            number=None, items=True, document=False, issue=None):
    today = business_today()
    row = Invoice(organization_id=org_id, kind=kind, number=number or f"INV-{uuid4().hex[:8]}",
                  status=status, total_paise=total, subtotal_paise=total, due_date=due,
                  issue_date=issue or today - timedelta(days=30),
                  customer_id=party.id if kind == "receivable" else None,
                  supplier_id=party.id if kind == "payable" else None)
    session.add(row)
    session.flush()
    if items:
        session.add(InvoiceItem(organization_id=org_id, invoice_id=row.id, description="Goods",
                                quantity=1, unit_price_paise=total, line_total_paise=total))
    if document:
        session.add(FinancialDocument(organization_id=org_id, invoice_id=row.id,
                                      storage_key=f"k/{uuid4().hex}", filename="po.pdf",
                                      content_type="application/pdf", sha256="0" * 64))
    session.flush()
    return row


def pay(session, org_id, inv, amount, method="upi", **extra):
    payment = Payment(organization_id=org_id, customer_id=inv.customer_id, amount_paise=amount,
                      method=method, status="confirmed",
                      external_reference=f"REF-{uuid4().hex}", **extra)
    session.add(payment)
    session.flush()
    allocate_payment(session, org_id, payment.id, inv.id, amount)
    session.flush()
    return payment


def gateway_payment(session, org_id, cust, amount, captured, settlement="unsettled"):
    payment = Payment(organization_id=org_id, customer_id=cust.id, amount_paise=amount,
                      method="razorpay", provider="razorpay",
                      provider_payment_id=f"pay_{uuid4().hex[:14]}", status="confirmed",
                      settlement_status=settlement, captured_at=captured)
    session.add(payment)
    session.flush()
    return payment


def bank_balance(session, org_id, amount, as_of, label="Current account"):
    row = CashBalanceSnapshot(organization_id=org_id, kind="bank", account_label=label,
                              balance_paise=amount, as_of=as_of, source="manual_entry")
    session.add(row)
    session.flush()
    return row


def cash_count(session, org_id, amount, as_of, label="Cash box"):
    row = CashBalanceSnapshot(organization_id=org_id, kind="physical_cash", account_label=label,
                              balance_paise=amount, as_of=as_of, source="cash_count")
    session.add(row)
    session.flush()
    return row


def bank_txn(session, org_id, user_id, amount, booked, status="unmatched", imp=None):
    if imp is None:
        imp = BankStatementImport(organization_id=org_id, filename="stmt.csv",
                                  sha256=uuid4().hex + uuid4().hex, imported_by=user_id)
        session.add(imp)
        session.flush()
    row = BankTransaction(organization_id=org_id, import_id=imp.id, fingerprint=uuid4().hex,
                          booked_at=booked, amount_paise=amount, reference="NEFT",
                          status=status)
    # Phase 5 adds direction and classification columns that must agree with the sign.
    if hasattr(BankTransaction, "direction"):
        row.direction = "credit" if amount > 0 else "debit"
    if hasattr(BankTransaction, "classification") and amount < 0:
        row.classification = "debit"
    session.add(row)
    session.flush()
    return row


def ledger(session, org_id, amount, source_type="cash_payment", source_id=None):
    row = CashLedgerEntry(organization_id=org_id, amount_paise=amount, source_type=source_type,
                          source_id=source_id or uuid4(), description=source_type)
    session.add(row)
    session.flush()
    return row


def obligation(session, org_id, amount, due, category="rent", **extra):
    row = FinancialObligation(organization_id=org_id, description=f"{category} payment",
                              amount_paise=amount, due_date=due, category=category,
                              status="planned", **extra)
    session.add(row)
    session.flush()
    return row


def dispute(session, org_id, inv, status="open", amount=None):
    row = Dispute(organization_id=org_id, invoice_id=inv.id, customer_id=inv.customer_id,
                  reason="Short delivery", status=status, disputed_amount_paise=amount,
                  category="incomplete_delivery", priority="high")
    session.add(row)
    session.flush()
    return row


def agreement(session, org_id, inv, schedule, kind="instalment"):
    """schedule: list of (due_date, amount, paid, status)."""
    row = PaymentAgreement(organization_id=org_id, invoice_id=inv.id, status="accepted",
                           kind=kind, proposed_by_type="business",
                           payable_paise=sum(s[1] for s in schedule),
                           customer_decision="accepted", business_decision="accepted",
                           accepted_at=datetime.now(UTC))
    session.add(row)
    session.flush()
    for index, (due, amount, paid, status) in enumerate(schedule, start=1):
        session.add(InstalmentSchedule(organization_id=org_id, agreement_id=row.id,
                                       invoice_id=inv.id, sequence=index, due_date=due,
                                       amount_paise=amount, paid_paise=paid, status=status))
    session.flush()
    return row
