"""Optional idempotent fictional demo seed. Requires CASHBRIDGE_DEMO_PASSWORD."""

import os
from datetime import UTC, date, datetime, timedelta
from hashlib import sha256

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.db.session import get_engine
from app.models import (
    BankStatementImport,
    BankTransaction,
    Customer,
    Dispute,
    FinancialObligation,
    Invoice,
    Membership,
    Organization,
    Payment,
    Supplier,
    User,
)
from app.services.allocations import allocate_payment

SLUG = "cashbridge-fictional-demo"


def main() -> None:
    password = os.environ.get("CASHBRIDGE_DEMO_PASSWORD")
    if not password or len(password) < 12:
        raise SystemExit("Set CASHBRIDGE_DEMO_PASSWORD to at least 12 characters")
    with Session(get_engine()) as session, session.begin():
        existing = session.scalar(select(Organization).where(Organization.slug == SLUG))
        if existing:
            if not existing.is_demo:
                raise SystemExit("Demo slug belongs to non-demo organization")
            print("Demo organization already exists; no records changed")
            return
        organization = Organization(name="CashBridge Fictional Demo", slug=SLUG, is_demo=True)
        user = User(email="demo-owner@cashbridge.example", full_name="Asha Mehta",
                    password_hash=hash_password(password))
        session.add_all([organization, user])
        session.flush()
        session.add(Membership(organization_id=organization.id, user_id=user.id, role="owner"))
        customer = Customer(organization_id=organization.id, name="Blue Lotus Retail",
                            email="accounts@bluelotus.example")
        supplier = Supplier(organization_id=organization.id, name="Riverbend Packaging")
        session.add_all([customer, supplier])
        session.flush()
        invoice = Invoice(organization_id=organization.id, customer_id=customer.id,
                          number="DEMO-2026-001", status="issued", subtotal_paise=125_000,
                          total_paise=125_000, issue_date=date.today(),
                          issued_at=datetime.now(UTC), due_date=date.today() + timedelta(days=14))
        payment = Payment(organization_id=organization.id, customer_id=customer.id,
                          amount_paise=50_000, method="upi", status="confirmed",
                          external_reference="DEMO-UPI-001")
        statement = BankStatementImport(organization_id=organization.id,
                                        filename="fictional-demo-statement.csv",
                                        sha256=sha256(b"cashbridge fictional demo").hexdigest(),
                                        imported_by=user.id)
        session.add_all([invoice, payment, statement])
        session.flush()
        allocate_payment(session, organization.id, payment.id, invoice.id, 50_000)
        session.add_all([
            BankTransaction(organization_id=organization.id, import_id=statement.id,
                            external_id="DEMO-BANK-001",
                            fingerprint=sha256(b"DEMO-BANK-001").hexdigest(),
                            booked_at=datetime.now(UTC), amount_paise=20_000,
                            reference="Blue Lotus upcoming transfer"),
            Dispute(organization_id=organization.id, invoice_id=invoice.id,
                    customer_id=customer.id, reason="Fictional delivery quantity query"),
            FinancialObligation(organization_id=organization.id, supplier_id=supplier.id,
                                description="Packaging supplies", amount_paise=32_000,
                                due_date=date.today() + timedelta(days=10)),
        ])
    print("Created fictional demo organization")


if __name__ == "__main__":
    main()
