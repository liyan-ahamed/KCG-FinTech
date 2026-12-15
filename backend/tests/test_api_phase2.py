"""End-to-end API tests for Phase 2 against the isolated PostgreSQL test database."""

from datetime import UTC, date, datetime, timedelta
from uuid import UUID, uuid4

import pytest
from sqlalchemy import select

from app.models import AuditLog, Payment, PaymentAllocation, PortalToken
from app.services.allocations import allocate_payment
from app.services.invoices import line_amounts

API = "/api/v1"
PASSWORD = "correct horse battery staple"


def register(client, email=None, password=PASSWORD):
    email = email or f"user-{uuid4().hex[:10]}@example.com"
    response = client.post(f"{API}/auth/register",
                           json={"email": email, "full_name": "Test User", "password": password})
    assert response.status_code == 201, response.text
    return response.json()


def login(client, email, password=PASSWORD):
    response = client.post(f"{API}/auth/login", json={"email": email, "password": password})
    assert response.status_code == 200, response.text
    return response.json()


def auth(tokens):
    return {"Authorization": f"Bearer {tokens['access_token']}"}


def new_user(client):
    user = register(client)
    return user, auth(login(client, user["email"]))


def new_org(client, headers):
    response = client.post(f"{API}/organizations", headers=headers,
                           json={"name": "Acme Traders", "slug": f"acme-{uuid4().hex[:12]}"})
    assert response.status_code == 201, response.text
    return response.json()


def add_member(client, org, owner_headers, role):
    user, headers = new_user(client)
    response = client.post(f"{API}/organizations/{org['id']}/memberships", headers=owner_headers,
                           json={"user_id": user["id"], "role": role})
    assert response.status_code == 201, response.text
    return user, headers, response.json()


def create_customer(client, org, headers, **extra):
    body = {"name": "Blue Lotus Retail", "email": "accounts@bluelotus.example", **extra}
    response = client.post(f"{API}/organizations/{org['id']}/customers", headers=headers, json=body)
    assert response.status_code == 201, response.text
    return response.json()


def create_invoice(client, org, headers, customer, number=None, items=None, **extra):
    body = {"customer_id": customer["id"], "number": number or f"INV-{uuid4().hex[:8]}",
            "due_date": str(date.today() + timedelta(days=30)),
            "items": items or [{"description": "Packaging supply", "quantity": 2,
                                "unit_price_paise": 125_000}], **extra}
    response = client.post(f"{API}/organizations/{org['id']}/invoices", headers=headers, json=body)
    assert response.status_code == 201, response.text
    return response.json()


@pytest.fixture
def owner(client):
    user, headers = new_user(client)
    org = new_org(client, headers)
    return {"user": user, "headers": headers, "org": org}


# Authentication ------------------------------------------------------------------------------

def test_register_login_me_and_duplicates(client):
    user = register(client, email="Mixed.Case@Example.com")
    assert user["email"] == "mixed.case@example.com"
    assert "password_hash" not in user and "password" not in user
    assert client.post(f"{API}/auth/register", json={"email": "mixed.case@example.com",
                       "full_name": "Again", "password": PASSWORD}).status_code == 409
    assert client.post(f"{API}/auth/register", json={"email": "short@example.com",
                       "full_name": "Weak", "password": "short"}).status_code == 422
    tokens = login(client, "MIXED.case@example.com")
    assert tokens["token_type"] == "bearer" and tokens["expires_in"] == 900
    me = client.get(f"{API}/auth/me", headers=auth(tokens))
    assert me.status_code == 200 and me.json()["id"] == user["id"]


def test_invalid_credentials(client):
    user = register(client)
    wrong = client.post(f"{API}/auth/login", json={"email": user["email"], "password": "wrong-pw"})
    unknown = client.post(f"{API}/auth/login",
                          json={"email": "nobody@example.com", "password": PASSWORD})
    assert wrong.status_code == unknown.status_code == 401
    assert wrong.json() == unknown.json() == {"detail": "Invalid credentials"}
    assert client.get(f"{API}/auth/me").status_code == 401
    assert client.get(f"{API}/auth/me", headers={"Authorization": "Bearer junk"}).status_code == 401


def test_refresh_rotation_and_reuse_detection(client):
    user = register(client)
    first = login(client, user["email"])
    rotated = client.post(f"{API}/auth/refresh", json={"refresh_token": first["refresh_token"]})
    assert rotated.status_code == 200
    second = rotated.json()
    assert second["refresh_token"] != first["refresh_token"]
    # Reusing the rotated token is rejected and revokes the whole family.
    reuse = client.post(f"{API}/auth/refresh", json={"refresh_token": first["refresh_token"]})
    assert reuse.status_code == 401
    assert client.post(f"{API}/auth/refresh",
                       json={"refresh_token": second["refresh_token"]}).status_code == 401
    # Access tokens are not accepted as refresh tokens.
    assert client.post(f"{API}/auth/refresh",
                       json={"refresh_token": second["access_token"]}).status_code == 401


def test_refresh_token_expiry(client, db):
    from app.models import RefreshToken
    user = register(client)
    tokens = login(client, user["email"])
    row = db.scalar(select(RefreshToken).where(RefreshToken.user_id == user["id"]))
    row.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    db.commit()
    assert client.post(f"{API}/auth/refresh",
                       json={"refresh_token": tokens["refresh_token"]}).status_code == 401


def test_logout_revokes_refresh_family(client):
    user = register(client)
    tokens = login(client, user["email"])
    response = client.post(f"{API}/auth/logout", headers=auth(tokens),
                           json={"refresh_token": tokens["refresh_token"]})
    assert response.status_code == 204
    assert client.post(f"{API}/auth/refresh",
                       json={"refresh_token": tokens["refresh_token"]}).status_code == 401


def test_logout_ignores_other_users_tokens(client):
    victim = register(client)
    victim_tokens = login(client, victim["email"])
    _, attacker_headers = new_user(client)
    assert client.post(f"{API}/auth/logout", headers=attacker_headers,
                       json={"refresh_token": victim_tokens["refresh_token"]}).status_code == 204
    assert client.post(f"{API}/auth/refresh",
                       json={"refresh_token": victim_tokens["refresh_token"]}).status_code == 200


def test_deactivated_user_loses_access(client, db):
    from app.models import User
    user = register(client)
    tokens = login(client, user["email"])
    db.get(User, user["id"]).is_active = False
    db.commit()
    assert client.get(f"{API}/auth/me", headers=auth(tokens)).status_code == 401


# Organizations and roles ---------------------------------------------------------------------

def test_organization_creation_and_listing(client, owner):
    org = owner["org"]
    assert org["role"] == "owner"
    listing = client.get(f"{API}/organizations", headers=owner["headers"]).json()
    assert [o["id"] for o in listing["items"]] == [org["id"]]
    duplicate = client.post(f"{API}/organizations", headers=owner["headers"],
                            json={"name": "X", "slug": org["slug"]})
    assert duplicate.status_code == 409
    updated = client.patch(f"{API}/organizations/{org['id']}", headers=owner["headers"],
                           json={"name": "Acme Renamed"})
    assert updated.status_code == 200 and updated.json()["name"] == "Acme Renamed"


def test_membership_management_and_owner_safeguards(client, owner):
    org, headers = owner["org"], owner["headers"]
    _, admin_headers, admin_membership = add_member(client, org, headers, "admin")
    # Admin cannot grant owner, but can add staff by email.
    staff = register(client)
    assert client.post(f"{API}/organizations/{org['id']}/memberships", headers=admin_headers,
                       json={"email": staff["email"], "role": "owner"}).status_code == 403
    added = client.post(f"{API}/organizations/{org['id']}/memberships", headers=admin_headers,
                        json={"email": staff["email"], "role": "staff"})
    assert added.status_code == 201
    assert client.post(f"{API}/organizations/{org['id']}/memberships", headers=admin_headers,
                       json={"email": staff["email"], "role": "staff"}).status_code == 409
    members = client.get(f"{API}/organizations/{org['id']}/memberships", headers=headers).json()
    owner_membership = next(m for m in members["items"] if m["role"] == "owner")
    # The last owner cannot be demoted or removed.
    path = f"{API}/organizations/{org['id']}/memberships/{owner_membership['id']}"
    assert client.patch(path, headers=headers, json={"role": "admin"}).status_code == 409
    assert client.delete(path, headers=headers).status_code == 409
    assert client.delete(path, headers=admin_headers).status_code == 403
    # Removing a member revokes organization access immediately.
    member_path = f"{API}/organizations/{org['id']}/memberships/{admin_membership['id']}"
    assert client.delete(member_path, headers=headers).status_code == 204
    assert client.get(f"{API}/organizations/{org['id']}", headers=admin_headers).status_code == 404


def test_role_permissions(client, owner):
    org, headers = owner["org"], owner["headers"]
    _, auditor_headers, _ = add_member(client, org, headers, "auditor")
    _, staff_headers, _ = add_member(client, org, headers, "staff")
    _, accountant_headers, _ = add_member(client, org, headers, "accountant")
    base = f"{API}/organizations/{org['id']}"
    # Auditor: read-only, including audit logs.
    assert client.get(f"{base}/customers", headers=auditor_headers).status_code == 200
    assert client.get(f"{base}/audit-logs", headers=auditor_headers).status_code == 200
    assert client.post(f"{base}/customers", headers=auditor_headers,
                       json={"name": "Nope"}).status_code == 403
    # Staff: can create customers and invoices, cannot void, archive or manage members.
    customer = create_customer(client, org, staff_headers)
    invoice = create_invoice(client, org, staff_headers, customer)
    assert client.post(f"{base}/invoices/{invoice['id']}/void", headers=staff_headers,
                       json={"reason": "x"}).status_code == 403
    assert client.post(f"{base}/customers/{customer['id']}/archive",
                       headers=staff_headers).status_code == 403
    assert client.get(f"{base}/audit-logs", headers=staff_headers).status_code == 403
    assert client.post(f"{base}/memberships", headers=staff_headers,
                       json={"email": "x@example.com", "role": "staff"}).status_code == 403
    # Accountant can archive; owner can void.
    assert client.post(f"{base}/customers/{customer['id']}/archive",
                       headers=accountant_headers).status_code == 200
    assert client.post(f"{base}/invoices/{invoice['id']}/void", headers=headers,
                       json={"reason": "Raised in error"}).status_code == 200


def test_cross_organization_isolation(client, owner):
    org, headers = owner["org"], owner["headers"]
    customer = create_customer(client, org, headers)
    invoice = create_invoice(client, org, headers, customer)
    _, outsider_headers = new_user(client)
    other_org = new_org(client, outsider_headers)
    base = f"{API}/organizations/{org['id']}"
    # Outsider cannot reach the organization at all.
    for path in ("", "/customers", f"/customers/{customer['id']}", "/invoices",
                 f"/invoices/{invoice['id']}", "/memberships", "/audit-logs"):
        assert client.get(f"{base}{path}", headers=outsider_headers).status_code == 404, path
    # Using their own organization in the path with foreign IDs finds nothing.
    other = f"{API}/organizations/{other_org['id']}"
    assert client.get(f"{other}/customers/{customer['id']}",
                      headers=outsider_headers).status_code == 404
    assert client.get(f"{other}/invoices/{invoice['id']}",
                      headers=outsider_headers).status_code == 404
    assert client.post(f"{other}/invoices", headers=outsider_headers,
                       json={"customer_id": customer["id"], "number": "X-1",
                             "items": [{"description": "x", "quantity": 1,
                                        "unit_price_paise": 1}]}).status_code == 404
    assert client.post(f"{other}/invoices/{invoice['id']}/portal-tokens",
                       headers=outsider_headers, json={}).status_code == 404


# Customers and suppliers ---------------------------------------------------------------------

def test_customer_crud_search_archive(client, owner):
    org, headers = owner["org"], owner["headers"]
    base = f"{API}/organizations/{org['id']}/customers"
    first = create_customer(client, org, headers, name="Blue Lotus", external_ref="C-1",
                            gstin="29ABCDE1234F1Z5", phone="+91 98450 00000")
    create_customer(client, org, headers, name="Red Fern", email=None)
    assert client.post(base, headers=headers,
                       json={"name": "Dup", "external_ref": "C-1"}).status_code == 409
    assert client.post(base, headers=headers,
                       json={"name": "Bad", "email": "not-an-email"}).status_code == 422
    found = client.get(base, headers=headers, params={"q": "lotus"}).json()["items"]
    assert [c["id"] for c in found] == [first["id"]]
    page = client.get(base, headers=headers, params={"limit": 1}).json()
    assert len(page["items"]) == 1 and page["next_cursor"]
    rest = client.get(base, headers=headers, params={"limit": 1, "cursor": page["next_cursor"]})
    assert rest.json()["items"][0]["id"] != page["items"][0]["id"]
    updated = client.patch(f"{base}/{first['id']}", headers=headers,
                           json={"phone": "+91 80 1234 5678", "address": "MG Road"})
    assert updated.status_code == 200 and updated.json()["address"] == "MG Road"
    archived = client.post(f"{base}/{first['id']}/archive", headers=headers)
    assert archived.status_code == 200 and archived.json()["archived_at"]
    assert all(c["id"] != first["id"]
               for c in client.get(base, headers=headers).json()["items"])
    assert [c["id"] for c in client.get(base, headers=headers,
                                        params={"archived": True}).json()["items"]] == [first["id"]]
    assert client.get(f"{base}/{first['id']}", headers=headers).status_code == 200
    # Archived customers keep history but cannot receive new invoices.
    assert client.post(f"{API}/organizations/{org['id']}/invoices", headers=headers,
                       json={"customer_id": first["id"], "number": "A-1",
                             "items": [{"description": "x", "quantity": 1,
                                        "unit_price_paise": 1}]}).status_code == 409
    assert client.post(f"{base}/{first['id']}/restore", headers=headers).status_code == 200


def test_customer_balance_and_invoices(client, owner, db):
    org, headers = owner["org"], owner["headers"]
    customer = create_customer(client, org, headers)
    invoice = create_invoice(client, org, headers, customer)
    create_invoice(client, org, headers, customer)  # draft, excluded from open balance
    client.post(f"{API}/organizations/{org['id']}/invoices/{invoice['id']}/issue", headers=headers)
    payment = Payment(organization_id=UUID(org["id"]), customer_id=UUID(customer["id"]), amount_paise=50_000,
                      method="upi", status="confirmed")
    db.add(payment)
    db.commit()
    allocate_payment(db, payment.organization_id, payment.id, UUID(invoice["id"]), 50_000)
    db.commit()
    detail = client.get(f"{API}/organizations/{org['id']}/customers/{customer['id']}",
                        headers=headers).json()
    assert detail["balance"] == {"invoice_count": 2, "open_invoice_count": 1,
                                 "total_invoiced_paise": 250_000, "outstanding_paise": 200_000,
                                 "overdue_paise": 0, "currency": "INR"}
    invoices = client.get(f"{API}/organizations/{org['id']}/customers/{customer['id']}/invoices",
                          headers=headers).json()["items"]
    assert len(invoices) == 2


def test_supplier_and_payable_invoice(client, owner):
    org, headers = owner["org"], owner["headers"]
    base = f"{API}/organizations/{org['id']}"
    supplier = client.post(f"{base}/suppliers", headers=headers,
                           json={"name": "Riverbend Packaging", "phone": "080-1234"}).json()
    assert supplier["phone"] == "080-1234"
    payable = client.post(f"{base}/invoices", headers=headers,
                          json={"kind": "payable", "supplier_id": supplier["id"],
                                "number": "RB-778", "items": [{"description": "Boxes",
                                "quantity": 10, "unit_price_paise": 3_000}]})
    assert payable.status_code == 201
    assert payable.json()["kind"] == "payable" and payable.json()["customer_id"] is None
    mismatched = client.post(f"{base}/invoices", headers=headers,
                             json={"kind": "payable", "customer_id": supplier["id"],
                                   "number": "RB-779", "items": [{"description": "x",
                                   "quantity": 1, "unit_price_paise": 1}]})
    assert mismatched.status_code == 422
    listing = client.get(f"{base}/invoices", headers=headers, params={"kind": "payable"}).json()
    assert [i["number"] for i in listing["items"]] == ["RB-778"]
    balance = client.get(f"{base}/suppliers/{supplier['id']}", headers=headers).json()["balance"]
    assert balance["invoice_count"] == 1


# Invoices ------------------------------------------------------------------------------------

def test_line_calculation_rounding():
    # 3 x 333.33 = 999.99; less 0.99 discount = 999.00; 18% GST = 179.82.
    assert line_amounts(3, 33_333, 99, 1_800) == (17_982, 117_882)
    # Half-up: 0.5 paise rounds up, 0.4999 rounds down.
    assert line_amounts(1, 25, 0, 2_000) == (5, 30)
    assert line_amounts(1, 1, 0, 5_000) == (1, 2)
    assert line_amounts(1, 1, 0, 4_999) == (0, 1)


def test_invoice_calculation_and_draft_editing(client, owner):
    org, headers = owner["org"], owner["headers"]
    customer = create_customer(client, org, headers)
    invoice = create_invoice(client, org, headers, customer, items=[
        {"description": "Widget", "quantity": 3, "unit_price_paise": 33_333,
         "discount_paise": 99, "tax_rate_bps": 1_800},
        {"description": "Freight", "quantity": 1, "unit_price_paise": 50_000},
    ])
    assert (invoice["subtotal_paise"], invoice["discount_paise"], invoice["tax_paise"],
            invoice["total_paise"]) == (149_999, 99, 17_982, 167_882)
    assert invoice["status"] == "draft" and invoice["payment_status"] == "unpaid"
    assert invoice["outstanding_paise"] == 167_882 and invoice["dispute_status"] == "none"
    base = f"{API}/organizations/{org['id']}/invoices/{invoice['id']}"
    added = client.post(f"{base}/items", headers=headers,
                        json={"description": "Setup", "quantity": 1, "unit_price_paise": 1_000})
    assert added.status_code == 201 and added.json()["total_paise"] == 168_882
    freight = next(i for i in added.json()["items"] if i["description"] == "Freight")
    changed = client.patch(f"{base}/items/{freight['id']}", headers=headers,
                           json={"quantity": 2})
    assert changed.json()["total_paise"] == 218_882
    removed = client.delete(f"{base}/items/{freight['id']}", headers=headers)
    assert removed.status_code == 200 and removed.json()["total_paise"] == 118_882
    assert client.patch(f"{base}/items/{freight['id']}", headers=headers,
                        json={"quantity": 2}).status_code == 404
    bad_discount = client.post(f"{base}/items", headers=headers,
                               json={"description": "x", "quantity": 1, "unit_price_paise": 10,
                                     "discount_paise": 11})
    assert bad_discount.status_code == 422
    replaced = client.patch(base, headers=headers, json={
        "notes": "Net 30", "items": [{"description": "Only", "quantity": 1,
                                      "unit_price_paise": 500}]})
    assert replaced.json()["total_paise"] == 500 and len(replaced.json()["items"]) == 1


def test_client_cannot_write_amounts_or_statuses(client, owner):
    org, headers = owner["org"], owner["headers"]
    customer = create_customer(client, org, headers)
    invoice = create_invoice(client, org, headers, customer)
    base = f"{API}/organizations/{org['id']}/invoices/{invoice['id']}"
    for field, value in (("status", "issued"), ("total_paise", 1), ("outstanding_paise", 0),
                         ("paid_paise", 250_000), ("payment_status", "paid")):
        assert client.patch(base, headers=headers, json={field: value}).status_code == 422, field
    created = create_invoice(client, org, headers, customer, total_paise=1, status="issued",
                             outstanding_paise=0)
    assert created["total_paise"] == 250_000 and created["status"] == "draft"


def test_invoice_validation(client, owner):
    org, headers = owner["org"], owner["headers"]
    customer = create_customer(client, org, headers)
    base = f"{API}/organizations/{org['id']}/invoices"
    create_invoice(client, org, headers, customer, number="INV-DUP")
    item = [{"description": "x", "quantity": 1, "unit_price_paise": 100}]
    assert client.post(base, headers=headers, json={"customer_id": customer["id"],
                       "number": "INV-DUP", "items": item}).status_code == 409
    assert client.post(base, headers=headers, json={"customer_id": customer["id"],
                       "number": "N-1", "items": []}).status_code == 422
    assert client.post(base, headers=headers, json={"customer_id": customer["id"],
                       "number": "N-2", "issue_date": "2026-12-10", "due_date": "2026-12-01",
                       "items": item}).status_code == 422
    assert client.post(base, headers=headers, json={"customer_id": str(uuid4()),
                       "number": "N-3", "items": item}).status_code == 404
    assert client.post(base, headers=headers, json={"customer_id": customer["id"], "number": "N-4",
                       "items": [{"description": "x", "quantity": 0,
                                  "unit_price_paise": 1}]}).status_code == 422


def test_invoice_lifecycle_and_void_safeguards(client, owner, db):
    org, headers = owner["org"], owner["headers"]
    customer = create_customer(client, org, headers)
    invoice = create_invoice(client, org, headers, customer)
    base = f"{API}/organizations/{org['id']}/invoices/{invoice['id']}"
    issued = client.post(f"{base}/issue", headers=headers, json={})
    assert issued.status_code == 200
    assert issued.json()["status"] == "issued" and issued.json()["issued_at"]
    assert issued.json()["issue_date"] == str(datetime.now(UTC).date())
    assert client.post(f"{base}/issue", headers=headers).status_code == 409
    assert client.patch(base, headers=headers, json={"notes": "late"}).status_code == 409
    assert client.post(f"{base}/items", headers=headers, json={
        "description": "x", "quantity": 1, "unit_price_paise": 1}).status_code == 409
    # Partial payment through the existing allocation service.
    payment = Payment(organization_id=UUID(org["id"]), customer_id=UUID(customer["id"]), amount_paise=75_000,
                      method="bank", status="confirmed", external_reference="UTR-1")
    db.add(payment)
    db.commit()
    allocate_payment(db, payment.organization_id, payment.id, UUID(invoice["id"]), 75_000)
    db.commit()
    detail = client.get(base, headers=headers).json()
    assert (detail["paid_paise"], detail["outstanding_paise"], detail["payment_status"]) == (
        75_000, 175_000, "partially_paid")
    assert detail["payments"][0]["amount_paise"] == 75_000
    assert client.get(f"{base}/payments", headers=headers).json()[0]["method"] == "bank"
    partial = client.get(f"{API}/organizations/{org['id']}/invoices", headers=headers,
                         params={"payment_status": "partially_paid"}).json()["items"]
    assert [i["id"] for i in partial] == [invoice["id"]]
    # Void is refused while allocations are active, allowed once they are reversed.
    assert client.post(f"{base}/void", headers=headers,
                       json={"reason": "Duplicate"}).status_code == 409
    for allocation in db.scalars(select(PaymentAllocation)
                                 .where(PaymentAllocation.invoice_id == invoice["id"])):
        allocation.status = "reversed"
    db.commit()
    voided = client.post(f"{base}/void", headers=headers, json={"reason": "Duplicate"})
    assert voided.status_code == 200
    assert voided.json()["status"] == "void" and voided.json()["void_reason"] == "Duplicate"
    assert client.post(f"{base}/void", headers=headers, json={"reason": "x"}).status_code == 409
    assert client.post(f"{base}/issue", headers=headers).status_code == 409


def test_issue_requires_positive_total_and_items(client, owner):
    org, headers = owner["org"], owner["headers"]
    customer = create_customer(client, org, headers)
    invoice = create_invoice(client, org, headers, customer, items=[
        {"description": "Free sample", "quantity": 1, "unit_price_paise": 0}])
    base = f"{API}/organizations/{org['id']}/invoices/{invoice['id']}"
    assert client.post(f"{base}/issue", headers=headers).status_code == 409
    item_id = invoice["items"][0]["id"]
    client.delete(f"{base}/items/{item_id}", headers=headers)
    assert client.post(f"{base}/issue", headers=headers).json()["detail"] == (
        "Invoice needs at least one item")


def test_invoice_filters_and_overdue(client, owner):
    org, headers = owner["org"], owner["headers"]
    customer = create_customer(client, org, headers)
    past = str(date.today() - timedelta(days=3))
    overdue = create_invoice(client, org, headers, customer, number="OLD-1",
                             issue_date=str(date.today() - timedelta(days=30)), due_date=past)
    create_invoice(client, org, headers, customer, number="NEW-1")
    base = f"{API}/organizations/{org['id']}/invoices"
    client.post(f"{base}/{overdue['id']}/issue", headers=headers)
    result = client.get(base, headers=headers, params={"overdue": True}).json()["items"]
    assert [i["number"] for i in result] == ["OLD-1"] and result[0]["is_overdue"]
    assert [i["number"] for i in client.get(base, headers=headers, params={
        "status": "draft"}).json()["items"]] == ["NEW-1"]
    assert [i["number"] for i in client.get(base, headers=headers, params={
        "q": "old"}).json()["items"]] == ["OLD-1"]
    balance = client.get(f"{API}/organizations/{org['id']}/customers/{customer['id']}",
                         headers=headers).json()["balance"]
    assert balance["overdue_paise"] == 250_000


# Customer portal -----------------------------------------------------------------------------

def test_portal_invoice_token_scope_and_revocation(client, owner, db):
    org, headers = owner["org"], owner["headers"]
    customer = create_customer(client, org, headers)
    shared = create_invoice(client, org, headers, customer)
    unrelated = create_invoice(client, org, headers, customer)
    base = f"{API}/organizations/{org['id']}"
    for inv in (shared, unrelated):
        client.post(f"{base}/invoices/{inv['id']}/issue", headers=headers)
    issued = client.post(f"{base}/invoices/{shared['id']}/portal-tokens", headers=headers, json={})
    assert issued.status_code == 201
    body = issued.json()
    assert body["url"].endswith(f"/portal#token={body['token']}")
    stored = db.get(PortalToken, body["id"])
    assert stored.token_hash != body["token"] and body["token"] not in stored.token_hash
    portal = {"X-Portal-Token": body["token"]}
    listing = client.get(f"{API}/portal/invoices", headers=portal).json()["items"]
    assert [i["id"] for i in listing] == [shared["id"]]
    view = client.get(f"{API}/portal/invoices/{shared['id']}", headers=portal)
    assert view.status_code == 200
    data = view.json()
    assert data["outstanding_paise"] == 250_000 and data["organization"]["name"] == "Acme Traders"
    for internal in ("organization_id", "customer_id", "notes", "created_by", "kind"):
        assert internal not in data
    assert client.get(f"{API}/portal/invoices/{unrelated['id']}", headers=portal).status_code == 404
    assert client.get(f"{API}/portal/invoices").status_code == 401
    assert client.get(f"{API}/portal/invoices",
                      headers={"X-Portal-Token": "forged"}).status_code == 401
    # A business access token is not a portal token.
    assert client.get(f"{API}/portal/invoices", headers=headers).status_code == 401
    revoked = client.post(f"{base}/portal-tokens/{body['id']}/revoke", headers=headers)
    assert revoked.status_code == 200 and revoked.json()["revoked_at"]
    assert client.get(f"{API}/portal/invoices", headers=portal).status_code == 401
    assert client.get(f"{base}/portal-tokens", headers=headers,
                      params={"active": False}).json()["items"][0]["id"] == body["id"]


def test_portal_expiry_and_payment_history(client, owner, db):
    org, headers = owner["org"], owner["headers"]
    customer = create_customer(client, org, headers)
    invoice = create_invoice(client, org, headers, customer)
    base = f"{API}/organizations/{org['id']}"
    client.post(f"{base}/invoices/{invoice['id']}/issue", headers=headers)
    payment = Payment(organization_id=UUID(org["id"]), customer_id=UUID(customer["id"]), amount_paise=40_000,
                      method="upi", status="confirmed")
    db.add(payment)
    db.commit()
    allocate_payment(db, payment.organization_id, payment.id, UUID(invoice["id"]), 40_000)
    db.commit()
    body = client.post(f"{base}/customers/{customer['id']}/portal-tokens", headers=headers,
                       json={}).json()
    portal = {"X-Portal-Token": body["token"]}
    history = client.get(f"{API}/portal/invoices/{invoice['id']}/payments", headers=portal).json()
    assert history == [{"amount_paise": 40_000, "method": "upi",
                        "paid_at": history[0]["paid_at"]}]
    view = client.get(f"{API}/portal/invoices/{invoice['id']}", headers=portal).json()
    assert view["payment_status"] == "partially_paid" and view["outstanding_paise"] == 210_000
    db.get(PortalToken, body["id"]).expires_at = datetime.now(UTC) - timedelta(seconds=1)
    db.commit()
    assert client.get(f"{API}/portal/invoices", headers=portal).status_code == 401


def test_portal_hides_drafts_and_other_customers(client, owner):
    org, headers = owner["org"], owner["headers"]
    customer = create_customer(client, org, headers)
    other_customer = create_customer(client, org, headers, name="Other Buyer")
    draft = create_invoice(client, org, headers, customer)
    others = create_invoice(client, org, headers, other_customer)
    base = f"{API}/organizations/{org['id']}"
    client.post(f"{base}/invoices/{others['id']}/issue", headers=headers)
    assert client.post(f"{base}/invoices/{draft['id']}/portal-tokens", headers=headers,
                       json={}).status_code == 409
    token = client.post(f"{base}/customers/{customer['id']}/portal-tokens", headers=headers,
                        json={}).json()["token"]
    portal = {"X-Portal-Token": token}
    assert client.get(f"{API}/portal/invoices", headers=portal).json()["items"] == []
    assert client.get(f"{API}/portal/invoices/{draft['id']}", headers=portal).status_code == 404
    assert client.get(f"{API}/portal/invoices/{others['id']}", headers=portal).status_code == 404


def test_portal_token_expiry_validation(client, owner):
    org, headers = owner["org"], owner["headers"]
    customer = create_customer(client, org, headers)
    path = f"{API}/organizations/{org['id']}/customers/{customer['id']}/portal-tokens"
    too_far = (datetime.now(UTC) + timedelta(days=120)).isoformat()
    past = (datetime.now(UTC) - timedelta(days=1)).isoformat()
    assert client.post(path, headers=headers, json={"expires_at": too_far}).status_code == 422
    assert client.post(path, headers=headers, json={"expires_at": past}).status_code == 422


# Audit logging -------------------------------------------------------------------------------

def test_audit_trail_without_secrets(client, owner, db):
    org, headers = owner["org"], owner["headers"]
    customer = create_customer(client, org, headers)
    invoice = create_invoice(client, org, headers, customer)
    base = f"{API}/organizations/{org['id']}"
    client.post(f"{base}/invoices/{invoice['id']}/issue", headers=headers)
    token = client.post(f"{base}/invoices/{invoice['id']}/portal-tokens", headers=headers,
                        json={}).json()
    client.post(f"{base}/portal-tokens/{token['id']}/revoke", headers=headers)
    client.post(f"{base}/invoices/{invoice['id']}/void", headers=headers, json={"reason": "Test"})
    actions = {e["action"] for e in client.get(f"{base}/audit-logs", headers=headers,
                                                params={"limit": 200}).json()["items"]}
    assert {"organization.created", "membership.created", "customer.created", "invoice.created",
            "invoice.issued", "portal_token.created", "portal_token.revoked",
            "invoice.voided"} <= actions
    entries = db.scalars(select(AuditLog)).all()
    auth_actions = {e.action for e in entries if e.organization_id is None}
    assert {"auth.registered", "auth.login"} <= auth_actions
    serialized = str([(e.before, e.after) for e in entries])
    assert token["token"] not in serialized and PASSWORD not in serialized
    assert "password" not in serialized and "token_hash" not in serialized
    issued = next(e for e in entries if e.action == "invoice.issued")
    assert issued.actor_id is not None and issued.created_at.tzinfo is not None
    assert issued.before["status"] == "draft" and issued.after["status"] == "issued"
    filtered = client.get(f"{base}/audit-logs", headers=headers,
                          params={"entity_id": invoice["id"]}).json()["items"]
    assert {e["entity_type"] for e in filtered} == {"invoice"}
