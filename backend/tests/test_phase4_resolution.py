"""Payment Resolution Centre: disputes, assignment, documents, messages, isolation, audit."""

from datetime import timedelta

from sqlalchemy import select

from app.models import AuditLog, Dispute, Notification, PortalToken
from app.services.allocations import outstanding_paise
from app.services.common import business_today, now
from tests.conftest import portal_headers

PDF = ("po.pdf", b"%PDF-1.4\n1 0 obj<<>>endobj\ntrailer<<>>\n%%EOF\n", "application/pdf")


def raise_dispute(client, headers, invoice_id, **body):
    payload = {"reason": "Billed 10 units, received 8", "category": "incorrect_amount",
               "disputed_amount_paise": 20_000} | body
    return client.post(f"/api/v1/portal/invoices/{invoice_id}/disputes", json=payload,
                       headers=headers)


def base(world):
    return f"/api/v1/organizations/{world.org_id}/disputes"


def test_customer_raises_dispute_without_changing_balance(client, session, world):
    headers = portal_headers(session, world)
    response = raise_dispute(client, headers, world.invoice_id)
    assert response.status_code == 201, response.text
    dispute = response.json()
    assert dispute["status"] == "open" and dispute["category"] == "incorrect_amount"
    assert dispute["priority"] == "high"
    assert outstanding_paise(session, world.org_id, world.invoice_id) == 100_000
    detail = client.get(f"/api/v1/portal/disputes/{dispute['id']}", headers=headers).json()
    assert [m["sender_type"] for m in detail["messages"]] == ["customer", "system"]
    assert "author_user_id" not in detail["messages"][0]
    assert session.scalar(select(AuditLog).where(AuditLog.entity_id == dispute["id"],
                                                 AuditLog.action == "dispute.created"))
    assert session.scalar(select(Notification).where(
        Notification.entity_id == dispute["id"], Notification.recipient_type == "organization"))


def test_v1_contract_body_and_all_categories(client, session, world):
    headers = portal_headers(session, world)
    legacy = client.post(f"/api/v1/portal/invoices/{world.invoice_id}/disputes",
                         json={"reason": "General query"}, headers=headers)
    assert legacy.status_code == 201 and legacy.json()["category"] == "general"
    for category in ("incomplete_delivery", "quality_issue", "missing_documents",
                     "approval_delay"):
        assert raise_dispute(client, headers, world.invoice_id, category=category,
                             disputed_amount_paise=None).status_code == 201
    expected = raise_dispute(client, headers, world.invoice_id,
                             category="expected_payment_date", disputed_amount_paise=None,
                             expected_payment_date=str(business_today() + timedelta(days=5)))
    assert expected.status_code == 201
    assert expected.json()["expected_payment_date"] is not None


def test_dispute_validation_and_duplicates(client, session, world):
    headers = portal_headers(session, world)
    assert raise_dispute(client, headers, world.invoice_id,
                         disputed_amount_paise=None).status_code == 400
    assert raise_dispute(client, headers, world.invoice_id,
                         disputed_amount_paise=200_000).status_code == 400
    assert raise_dispute(client, headers, world.invoice_id, category="expected_payment_date",
                         disputed_amount_paise=None).status_code == 400
    assert raise_dispute(client, headers, world.invoice_id).status_code == 201
    assert raise_dispute(client, headers, world.invoice_id).status_code == 409


def test_assignment_review_and_permissions(client, session, world):
    dispute_id = raise_dispute(client, portal_headers(session, world), world.invoice_id).json()["id"]
    url = f"{base(world)}/{dispute_id}/assignment"
    body = {"assigned_to": str(world.users["staff"]), "priority": "urgent"}
    assert client.post(url, json=body, headers=world.auth("staff")).status_code == 403
    response = client.post(url, json=body, headers=world.auth("accountant"))
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "reviewing"
    assert response.json()["assigned_to"] == str(world.users["staff"])
    assert response.json()["priority"] == "urgent"
    bad = client.post(url, json={"assigned_to": str(world.foreign_admin_id)},
                      headers=world.auth("admin"))
    assert bad.status_code == 400
    listing = client.get(base(world), params={"status": "reviewing", "priority": "urgent",
                                              "assigned_to": str(world.users["staff"])},
                         headers=world.auth("staff")).json()
    assert [item["id"] for item in listing["items"]] == [dispute_id]
    assert client.get(base(world), params={"unassigned": True},
                      headers=world.auth("staff")).json()["items"] == []
    assigned = session.scalar(select(Notification).where(
        Notification.user_id == world.users["staff"], Notification.entity_id == dispute_id))
    assert assigned is not None


def test_document_request_round_trip(client, session, world):
    headers = portal_headers(session, world)
    dispute_id = raise_dispute(client, headers, world.invoice_id).json()["id"]
    request = client.post(f"{base(world)}/{dispute_id}/document-requests",
                          json={"description": "Goods received note"},
                          headers=world.auth("staff"))
    assert request.status_code == 201
    request_id = request.json()["id"]
    assert request.json()["direction"] == "to_customer"
    assert session.get(Dispute, dispute_id).status == "awaiting_customer"
    upload = client.post(f"/api/v1/portal/disputes/{dispute_id}/documents", headers=headers,
                         files={"file": PDF}, data={"document_request_id": request_id})
    assert upload.status_code == 201, upload.text
    assert upload.json()["document"]["source"] == "customer"
    assert session.get(Dispute, dispute_id).status == "reviewing"
    review = client.post(f"{base(world)}/{dispute_id}/document-requests/{request_id}/review",
                         json={"decision": "accepted"}, headers=world.auth("staff"))
    assert review.status_code == 200 and review.json()["status"] == "accepted"
    again = client.post(f"{base(world)}/{dispute_id}/document-requests/{request_id}/review",
                        json={"decision": "rejected"}, headers=world.auth("staff"))
    assert again.status_code == 409


def test_customer_requests_missing_documents_and_staff_supplies(client, session, world):
    headers = portal_headers(session, world)
    dispute_id = raise_dispute(client, headers, world.invoice_id, category="missing_documents",
                               disputed_amount_paise=None).json()["id"]
    request = client.post(f"/api/v1/portal/disputes/{dispute_id}/document-requests",
                          json={"description": "Purchase order PO-77"}, headers=headers)
    assert request.status_code == 201 and request.json()["direction"] == "to_business"
    # The customer cannot fulfil a request addressed to the business.
    wrong = client.post(f"/api/v1/portal/disputes/{dispute_id}/documents", headers=headers,
                        files={"file": PDF}, data={"document_request_id": request.json()["id"]})
    assert wrong.status_code == 409
    upload = client.post(f"{base(world)}/{dispute_id}/documents", headers=world.auth("staff"),
                         files={"file": PDF},
                         data={"document_request_id": request.json()["id"], "note": "PO attached"})
    assert upload.status_code == 201
    detail = client.get(f"/api/v1/portal/disputes/{dispute_id}", headers=headers).json()
    assert detail["document_requests"][0]["status"] == "accepted"
    assert detail["documents"][0]["filename"] == "po.pdf"


def test_upload_limits(client, session, world):
    headers = portal_headers(session, world)
    dispute_id = raise_dispute(client, headers, world.invoice_id).json()["id"]
    url = f"/api/v1/portal/disputes/{dispute_id}/documents"
    assert client.post(url, headers=headers, files={"file": ("a.exe", b"MZ", "application/x-msdownload")}
                       ).status_code == 415
    assert client.post(url, headers=headers,
                       files={"file": ("big.pdf", b"x" * 4096, "application/pdf")}
                       ).status_code == 413


def test_messages_information_requests_and_resolution(client, session, world):
    headers = portal_headers(session, world)
    dispute_id = raise_dispute(client, headers, world.invoice_id).json()["id"]
    info = client.post(f"{base(world)}/{dispute_id}/request-information",
                       json={"body": "Please share the delivery challan"},
                       headers=world.auth("staff"))
    assert info.status_code == 201
    assert session.get(Dispute, dispute_id).status == "awaiting_customer"
    reply = client.post(f"/api/v1/portal/disputes/{dispute_id}/messages",
                        json={"body": "Challan attached later"}, headers=headers)
    assert reply.status_code == 201
    assert session.get(Dispute, dispute_id).status == "reviewing"
    staff_reply = client.post(f"{base(world)}/{dispute_id}/messages", json={"body": "Thanks"},
                              headers=world.auth("staff"))
    assert staff_reply.json()["author_user_id"] == str(world.users["staff"])

    resolve_url = f"{base(world)}/{dispute_id}/resolve"
    body = {"resolution": "resolved", "reason": "Credit note to follow via adjustment"}
    assert client.post(resolve_url, json=body, headers=world.auth("staff")).status_code == 403
    assert client.post(resolve_url, json=body, headers=world.auth("accountant")).status_code == 403
    resolved = client.post(resolve_url, json=body, headers=world.auth("admin"))
    assert resolved.status_code == 200
    assert resolved.json()["status"] == "resolved"
    assert resolved.json()["resolved_by"] == str(world.users["admin"])
    assert outstanding_paise(session, world.org_id, world.invoice_id) == 100_000
    # Closed requests reject further changes and invalid transitions.
    assert client.post(resolve_url, json={"resolution": "rejected", "reason": "x"},
                       headers=world.auth("admin")).status_code == 409
    assert client.post(f"/api/v1/portal/disputes/{dispute_id}/messages", json={"body": "?"},
                       headers=headers).status_code == 409
    history = client.get(f"{base(world)}/{dispute_id}/history", headers=world.auth("staff"))
    actions = [entry["action"] for entry in history.json()]
    assert actions[0] == "dispute.created" and actions[-1] == "dispute.resolved"
    assert "dispute.information_requested" in actions


def test_reject_with_reason(client, session, world):
    dispute_id = raise_dispute(client, portal_headers(session, world), world.invoice_id).json()["id"]
    response = client.post(f"{base(world)}/{dispute_id}/resolve",
                           json={"resolution": "rejected", "reason": "Quantities verified"},
                           headers=world.auth("owner"))
    assert response.status_code == 200
    assert response.json()["resolution_reason"] == "Quantities verified"


def test_tenant_and_customer_isolation(client, session, world):
    headers = portal_headers(session, world)
    dispute_id = raise_dispute(client, headers, world.invoice_id).json()["id"]
    # Member of another organization cannot see this organization at all.
    assert client.get(base(world), headers=world.foreign_auth()).status_code == 404
    foreign_url = f"/api/v1/organizations/{world.other_org_id}/disputes/{dispute_id}"
    assert client.get(foreign_url, headers=world.foreign_auth()).status_code == 404
    # Another customer of the same organization cannot read or act on it.
    other = portal_headers(session, world, customer_id=world.other_customer_id)
    assert client.get(f"/api/v1/portal/disputes/{dispute_id}", headers=other).status_code == 404
    assert client.get("/api/v1/portal/disputes", headers=other).json()["items"] == []
    assert raise_dispute(client, other, world.invoice_id).status_code == 404
    # Invoice-scoped token is limited to its invoice.
    scoped = portal_headers(session, world, invoice_id=world.second_invoice_id)
    assert client.get(f"/api/v1/portal/invoices/{world.invoice_id}",
                      headers=scoped).status_code == 404
    assert client.get(f"/api/v1/portal/disputes/{dispute_id}", headers=scoped).status_code == 404
    invoices = client.get("/api/v1/portal/invoices", headers=scoped).json()["items"]
    assert [i["id"] for i in invoices] == [str(world.second_invoice_id)]


def test_portal_token_lifecycle(client, session, world):
    assert client.get("/api/v1/portal/invoices").status_code == 401
    assert client.get("/api/v1/portal/invoices",
                      headers={"X-Portal-Token": "nope"}).status_code == 401
    issued = client.post(f"/api/v1/organizations/{world.org_id}/customers/{world.customer_id}"
                         "/portal-tokens",
                         json={"expires_at": (now() + timedelta(days=2)).isoformat()},
                         headers=world.auth("staff"))
    assert issued.status_code == 201
    token = issued.json()["token"]
    assert "#token=" in issued.json()["url"]
    stored = session.get(PortalToken, issued.json()["id"])
    assert stored.token_hash != token
    headers = {"X-Portal-Token": token}
    invoices = client.get("/api/v1/portal/invoices", headers=headers).json()["items"]
    assert {i["outstanding_paise"] for i in invoices} == {100_000, 50_000}
    stored.revoked_at = now()
    session.flush()
    assert client.get("/api/v1/portal/invoices", headers=headers).status_code == 401
    too_long = client.post(f"/api/v1/organizations/{world.org_id}/customers/{world.customer_id}"
                           "/portal-tokens",
                           json={"expires_at": (now() + timedelta(days=90)).isoformat()},
                           headers=world.auth("staff"))
    assert too_long.status_code == 422  # beyond PORTAL_TOKEN_MAX_DAYS
    expired = portal_headers(session, world, expires_in=timedelta(seconds=1))
    session.execute(PortalToken.__table__.update().where(
        PortalToken.customer_id == world.customer_id).values(expires_at=now() - timedelta(1)))
    assert client.get("/api/v1/portal/invoices", headers=expired).status_code == 401


def test_staff_requires_database_membership(client, session, world):
    from app.core.security import create_token
    outsider = {"Authorization": f"Bearer {create_token(str(world.foreign_admin_id), 'access', ['owner'])}"}
    assert client.get(base(world), headers=outsider).status_code == 404
    assert client.get(base(world)).status_code == 401
