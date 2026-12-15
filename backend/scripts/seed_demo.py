"""Idempotent fictional demonstration seed for the Phase 7 end-to-end scenario.

Creates (or reuses) only clearly fictional records in an organization flagged is_demo:
- owner and accountant users (password from CASHBRIDGE_DEMO_PASSWORD, never stored in Git),
- the customer "Blue Lotus Retail (Fictional)" and supplier "Riverbend Packaging (Fictional)",
- issued invoice DEMO-2026-0100 for Rs 1,00,000 (10,000,000 paise), due in 30 days.

It never creates payments, bank transactions or financing records: the Rs 30,000 payment must
come from a genuine Razorpay Test Mode checkout (or, when keys are unavailable, the clearly
labelled signed-webhook simulator), and bank, reconciliation and financing data belong to the
Phase 5 and Phase 6 modules. Re-running changes nothing that already exists.

Usage (from backend/, with DATABASE_URL set):
    CASHBRIDGE_DEMO_PASSWORD=... python -m scripts.seed_demo [--portal-token]
--portal-token issues a fresh 7-day invoice-scoped portal token and prints its URL once.
"""

import argparse
import os
from datetime import UTC, date, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.security import hash_password
from app.db.session import get_engine
from app.models import Customer, Invoice, InvoiceItem, Membership, Organization, Supplier, User
from app.services import audit, portal

SLUG = "cashbridge-fictional-demo"
INVOICE_NUMBER = "DEMO-2026-0100"
INVOICE_TOTAL_PAISE = 100_000 * 100  # Rs 1,00,000
USERS = (("demo-owner@cashbridge.example", "Asha Mehta (Fictional)", "owner"),
         ("demo-accountant@cashbridge.example", "Ravi Iyer (Fictional)", "accountant"))


def _get_or_create_user(session: Session, email: str, name: str, password: str) -> User:
    user = session.scalar(select(User).where(User.email == email))
    if user is None:
        user = User(email=email, full_name=name, password_hash=hash_password(password))
        session.add(user)
        session.flush()
        print(f"created user {email}")
    return user


def seed(session: Session, password: str, issue_portal_token: bool) -> None:
    organization = session.scalar(select(Organization).where(Organization.slug == SLUG))
    if organization is None:
        organization = Organization(name="CashBridge Fictional Demo", slug=SLUG, is_demo=True)
        session.add(organization)
        session.flush()
        print("created demo organization")
    elif not organization.is_demo:
        raise SystemExit("Demo slug belongs to a non-demo organization; nothing changed")
    org_id = organization.id

    users = {}
    for email, name, role in USERS:
        user = _get_or_create_user(session, email, name, password)
        users[role] = user
        if session.scalar(select(Membership).where(Membership.organization_id == org_id,
                                                   Membership.user_id == user.id)) is None:
            session.add(Membership(organization_id=org_id, user_id=user.id, role=role))
    owner = users["owner"]

    customer = session.scalar(select(Customer).where(
        Customer.organization_id == org_id, Customer.external_ref == "DEMO-CUST-001"))
    if customer is None:
        customer = Customer(organization_id=org_id, name="Blue Lotus Retail (Fictional)",
                            email="accounts@bluelotus.example", external_ref="DEMO-CUST-001")
        session.add(customer)
    if session.scalar(select(Supplier).where(Supplier.organization_id == org_id,
                                             Supplier.external_ref == "DEMO-SUP-001")) is None:
        session.add(Supplier(organization_id=org_id, name="Riverbend Packaging (Fictional)",
                             external_ref="DEMO-SUP-001"))
    session.flush()

    invoice = session.scalar(select(Invoice).where(Invoice.organization_id == org_id,
                                                   Invoice.number == INVOICE_NUMBER))
    if invoice is None:
        today = date.today()
        invoice = Invoice(organization_id=org_id, customer_id=customer.id, number=INVOICE_NUMBER,
                          status="issued", subtotal_paise=INVOICE_TOTAL_PAISE,
                          total_paise=INVOICE_TOTAL_PAISE, issue_date=today,
                          issued_at=datetime.now(UTC), due_date=today + timedelta(days=30),
                          notes="Fictional demonstration invoice")
        session.add(invoice)
        session.flush()
        session.add(InvoiceItem(organization_id=org_id, invoice_id=invoice.id,
                                description="Fictional retail stock (demo)", quantity=1,
                                unit_price_paise=INVOICE_TOTAL_PAISE,
                                line_total_paise=INVOICE_TOTAL_PAISE, position=0))
        audit.record(session, action="invoice.issued", entity_type="invoice",
                     entity_id=invoice.id, organization_id=org_id, actor_id=owner.id,
                     after={"number": INVOICE_NUMBER, "total_paise": INVOICE_TOTAL_PAISE,
                            "source": "fictional_demo_seed"})
        print(f"created issued invoice {INVOICE_NUMBER} for Rs 1,00,000")
    else:
        print(f"invoice {INVOICE_NUMBER} already exists; unchanged")

    if issue_portal_token:
        _, _, url = portal.issue(session, org_id, customer.id, invoice.id,
                                 datetime.now(UTC) + timedelta(days=7), owner.id)
        print("customer portal URL (shown once, valid 7 days):")
        print(url)
    print(f"organization_id={org_id} invoice_id={invoice.id}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--portal-token", action="store_true",
                        help="issue and print a fresh invoice-scoped portal URL")
    args = parser.parse_args()
    password = os.environ.get("CASHBRIDGE_DEMO_PASSWORD")
    if not password or len(password) < 12:
        raise SystemExit("Set CASHBRIDGE_DEMO_PASSWORD to at least 12 characters")
    with Session(get_engine()) as session, session.begin():
        seed(session, password, args.portal_token)


if __name__ == "__main__":
    main()
