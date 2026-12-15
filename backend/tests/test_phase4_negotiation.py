"""Smart payment negotiation, instalment schedules, discounts and payment link integration."""

from datetime import timedelta
from uuid import uuid4

import pytest
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.models import (
    AuditLog,
    FinancialAdjustment,
    InstalmentSchedule,
    Invoice,
    PaymentAgreement,
    RazorpayPaymentLink,
)
from app.services.allocations import outstanding_paise
from app.services.common import business_today, now
from tests.conftest import pay, portal_headers


def day(offset: int) -> str:
    return str(business_today() + timedelta(days=offset))


def org(world, path):
    return f"/api/v1/organizations/{world.org_id}{path}"


def customer_proposes(client, headers, invoice_id, **body):
    return client.post(f"/api/v1/portal/invoices/{invoice_id}/agreements", json=body,
                       headers=headers)


def instalment_plan(client, session, world):
    headers = portal_headers(session, world)
    response = customer_proposes(client, headers, world.invoice_id, kind="instalment",
                                 instalment_count=3, first_due_date=day(5))
    assert response.status_code == 201, response.text
    return headers, response.json()


def activate(client, world, agreement_id):
    response = client.post(org(world, f"/agreements/{agreement_id}/approve"),
                           headers=world.auth("admin"))
    assert response.status_code == 200, response.text
    return response.json()


def test_instalment_proposal_requires_authorized_approval(client, session, world):
    _, proposal = instalment_plan(client, session, world)
    assert proposal["status"] == "proposed"
    assert proposal["customer_decision"] == "accepted"
    assert proposal["business_decision"] == "pending"
    assert proposal["payable_paise"] == 100_000
    assert [i["amount_paise"] for i in proposal["proposed_schedule"]] == [33_333, 33_333, 33_334]
    url = org(world, f"/agreements/{proposal['id']}/approve")
    assert client.post(url, headers=world.auth("staff")).status_code == 403
    assert client.post(url, headers=world.auth("accountant")).status_code == 403
    assert client.post(url, headers=world.foreign_auth()).status_code == 404
    assert session.scalars(select(InstalmentSchedule)).all() == []
    approved = activate(client, world, proposal["id"])
    assert approved["status"] == "accepted" and approved["approved_by"] == str(world.users["admin"])
    detail = client.get(org(world, f"/agreements/{proposal['id']}"),
                        headers=world.auth("staff")).json()
    instalments = detail["instalments"]
    assert [i["sequence"] for i in instalments] == [1, 2, 3]
    assert sum(i["amount_paise"] for i in instalments) == 100_000
    assert {i["invoice_id"] for i in instalments} == {str(world.invoice_id)}
    invoice = session.get(Invoice, world.invoice_id)
    assert invoice.total_paise == 100_000 and invoice.due_date == business_today() + timedelta(10)
    assert [e["action"] for e in detail["events"]] == ["agreement.proposed",
                                                       "agreement.business_approved",
                                                       "agreement.activated"]
    # v1 contract alias cannot approve twice.
    assert client.post(org(world, f"/agreements/{proposal['id']}/accept"),
                       headers=world.auth("admin")).status_code == 409


def test_counteroffer_preserves_history(client, session, world):
    headers = portal_headers(session, world)
    first = customer_proposes(client, headers, world.invoice_id,
                              proposed_due_date=day(40)).json()
    assert first["kind"] == "extension"
    counter = client.post(org(world, f"/agreements/{first['id']}/counter"),
                          json={"kind": "instalment",
                                "instalments": [{"due_date": day(20), "amount_paise": 60_000},
                                                {"due_date": day(35), "amount_paise": 40_000}]},
                          headers=world.auth("admin"))
    assert counter.status_code == 201, counter.text
    counter = counter.json()
    assert counter["previous_agreement_id"] == first["id"]
    assert counter["business_decision"] == "accepted"
    assert counter["customer_decision"] == "pending"
    # The countered proposal is preserved, not overwritten.
    assert session.get(PaymentAgreement, first["id"]).status == "countered"
    # A customer cannot respond to its own (now superseded) proposal.
    assert client.post(f"/api/v1/portal/agreements/{first['id']}/accept",
                       headers=headers).status_code == 409
    accepted = client.post(f"/api/v1/portal/agreements/{counter['id']}/accept", headers=headers)
    assert accepted.status_code == 200 and accepted.json()["status"] == "accepted"
    detail = client.get(f"/api/v1/portal/agreements/{counter['id']}", headers=headers).json()
    assert [h["id"] for h in detail["history"]] == [first["id"], counter["id"]]
    assert [h["status"] for h in detail["history"]] == ["countered", "accepted"]
    assert [i["amount_paise"] for i in detail["instalments"]] == [60_000, 40_000]


def test_customer_counter_and_rejection(client, session, world):
    headers = portal_headers(session, world)
    offer = client.post(org(world, f"/invoices/{world.invoice_id}/agreements"),
                        json={"kind": "extension", "proposed_due_date": day(20)},
                        headers=world.auth("owner")).json()
    countered = client.post(f"/api/v1/portal/agreements/{offer['id']}/counter",
                            json={"kind": "instalment", "instalment_count": 2,
                                  "first_due_date": day(15), "frequency": "fortnightly"},
                            headers=headers)
    assert countered.status_code == 201
    rejected = client.post(org(world, f"/agreements/{countered.json()['id']}/reject"),
                           json={"reason": "Too long"}, headers=world.auth("admin"))
    assert rejected.status_code == 200
    assert rejected.json()["status"] == "rejected"
    assert rejected.json()["decision_reason"] == "Too long"
    assert client.post(org(world, f"/agreements/{countered.json()['id']}/approve"),
                       headers=world.auth("admin")).status_code == 409


def test_customer_restrictions(client, session, world):
    headers = portal_headers(session, world)
    discount = customer_proposes(client, headers, world.invoice_id, kind="early_discount",
                                 discount_paise=1_000, discount_deadline=day(3))
    assert discount.status_code == 403
    # Customers cannot shorten/keep the due date through an "extension".
    assert customer_proposes(client, headers, world.invoice_id,
                             proposed_due_date=day(5)).status_code == 400
    proposal = customer_proposes(client, headers, world.invoice_id,
                                 proposed_due_date=day(30)).json()
    # Customers cannot approve on the business side or cancel an active agreement.
    assert client.post(org(world, f"/agreements/{proposal['id']}/approve"),
                       headers=headers).status_code == 401
    assert client.post(f"/api/v1/portal/agreements/{proposal['id']}/accept",
                       headers=headers).status_code == 409
    activate(client, world, proposal["id"])
    cancel = client.post(f"/api/v1/portal/agreements/{proposal['id']}/cancel",
                         json={"reason": "changed mind"}, headers=headers)
    assert cancel.status_code == 403
    assert session.get(Invoice, world.invoice_id).due_date == business_today() + timedelta(10)


def test_schedule_validation(client, session, world):
    headers = portal_headers(session, world)
    mismatch = customer_proposes(client, headers, world.invoice_id, kind="instalment",
                                 instalments=[{"due_date": day(5), "amount_paise": 50_000},
                                              {"due_date": day(10), "amount_paise": 40_000}])
    assert mismatch.status_code == 400 and "payable balance" in mismatch.json()["detail"]
    unordered = customer_proposes(client, headers, world.invoice_id, kind="instalment",
                                  instalments=[{"due_date": day(10), "amount_paise": 50_000},
                                               {"due_date": day(5), "amount_paise": 50_000}])
    assert unordered.status_code == 400
    past = customer_proposes(client, headers, world.invoice_id, kind="instalment",
                             instalments=[{"due_date": day(-1), "amount_paise": 50_000},
                                          {"due_date": day(5), "amount_paise": 50_000}])
    assert past.status_code == 400
    too_far = customer_proposes(client, headers, world.invoice_id, proposed_due_date=day(400))
    assert too_far.status_code == 400
    commitment = customer_proposes(client, headers, world.invoice_id, kind="commitment",
                                   proposed_due_date=day(4), amount_paise=200_000)
    assert commitment.status_code == 400


def test_duplicate_and_overlapping_agreements(client, session, world):
    headers, proposal = instalment_plan(client, session, world)
    again = customer_proposes(client, headers, world.invoice_id, proposed_due_date=day(30))
    assert again.status_code == 409
    activate(client, world, proposal["id"])
    overlapping = customer_proposes(client, headers, world.invoice_id, proposed_due_date=day(30))
    assert overlapping.status_code == 409
    # Database backstop: a second active agreement for the same invoice is impossible.
    with pytest.raises(IntegrityError), session.begin_nested():
        session.add(PaymentAgreement(organization_id=world.org_id, invoice_id=world.invoice_id,
                                     status="accepted", kind="extension"))
        session.flush()
    count = session.scalar(select(InstalmentSchedule.id).where(
        InstalmentSchedule.agreement_id == proposal["id"]).limit(1))
    assert count is not None


def test_replacement_supersedes_active_agreement(client, session, world):
    headers, proposal = instalment_plan(client, session, world)
    activate(client, world, proposal["id"])
    pay(session, world, 33_333)
    replacement = client.post(org(world, f"/invoices/{world.invoice_id}/agreements"),
                              json={"kind": "extension", "proposed_due_date": day(60),
                                    "replaces_agreement_id": proposal["id"]},
                              headers=world.auth("admin"))
    assert replacement.status_code == 201, replacement.text
    assert replacement.json()["payable_paise"] == 66_667
    assert session.get(PaymentAgreement, proposal["id"]).status == "accepted"
    accepted = client.post(f"/api/v1/portal/agreements/{replacement.json()['id']}/accept",
                           headers=headers)
    assert accepted.status_code == 200, accepted.text
    old_rows = session.scalars(select(InstalmentSchedule).where(
        InstalmentSchedule.agreement_id == proposal["id"]).order_by(
        InstalmentSchedule.sequence)).all()
    assert [r.status for r in old_rows] == ["paid", "cancelled", "cancelled"]
    assert session.get(PaymentAgreement, proposal["id"]).status == "replaced"
    new_rows = session.scalars(select(InstalmentSchedule).where(
        InstalmentSchedule.agreement_id == replacement.json()["id"])).all()
    assert [(r.amount_paise, r.status) for r in new_rows] == [(66_667, "pending")]


def test_stale_balance_blocks_approval(client, session, world):
    _, proposal = instalment_plan(client, session, world)
    pay(session, world, 10_000)
    stale = client.post(org(world, f"/agreements/{proposal['id']}/approve"),
                        headers=world.auth("admin"))
    assert stale.status_code == 409
    assert session.get(PaymentAgreement, proposal["id"]).status == "proposed"


def test_verified_payments_fulfil_instalments(client, session, world):
    _, proposal = instalment_plan(client, session, world)
    activate(client, world, proposal["id"])
    rows = lambda: session.scalars(select(InstalmentSchedule).where(
        InstalmentSchedule.agreement_id == proposal["id"]).order_by(
        InstalmentSchedule.sequence)).all()
    pay(session, world, 20_000)
    assert [(r.paid_paise, r.status) for r in rows()] == [(20_000, "partially_paid"),
                                                          (0, "pending"), (0, "pending")]
    pay(session, world, 30_000)
    assert [(r.paid_paise, r.status) for r in rows()] == [(33_333, "paid"),
                                                          (16_667, "partially_paid"),
                                                          (0, "pending")]
    pay(session, world, 50_000)
    assert [r.status for r in rows()] == ["paid", "paid", "paid"]
    agreement = session.get(PaymentAgreement, proposal["id"])
    assert agreement.status == "completed" and agreement.completed_at is not None
    assert outstanding_paise(session, world.org_id, world.invoice_id) == 0
    listing = client.get(org(world, "/instalments"), params={"status": "paid"},
                         headers=world.auth("staff")).json()
    assert len(listing["items"]) == 3 and listing["items"][0]["remaining_paise"] == 0


def test_early_payment_discount_applied_only_when_conditions_met(client, session, world):
    headers = portal_headers(session, world)
    offer = client.post(org(world, f"/invoices/{world.invoice_id}/agreements"),
                        json={"kind": "early_discount", "discount_paise": 5_000,
                              "discount_deadline": day(5),
                              "expires_at": (now() + timedelta(days=1)).isoformat()},
                        headers=world.auth("accountant"))
    assert offer.status_code == 201, offer.text
    offer = offer.json()
    assert offer["business_decision"] == "pending"
    assert offer["eligibility"]["required_payment_paise"] == 95_000
    accepted = client.post(f"/api/v1/portal/agreements/{offer['id']}/accept", headers=headers)
    assert accepted.json()["status"] == "proposed"  # still needs owner/admin approval
    activate(client, world, offer["id"])
    assert session.scalars(select(FinancialAdjustment)).all() == []
    pay(session, world, 60_000)
    assert outstanding_paise(session, world.org_id, world.invoice_id) == 40_000
    assert session.scalars(select(FinancialAdjustment)).all() == []
    pay(session, world, 35_000)
    adjustment = session.scalar(select(FinancialAdjustment).where(
        FinancialAdjustment.agreement_id == offer["id"]))
    assert adjustment.amount_paise == -5_000 and adjustment.status == "approved"
    assert adjustment.approved_by == world.users["admin"]
    assert outstanding_paise(session, world.org_id, world.invoice_id) == 0
    assert session.get(Invoice, world.invoice_id).total_paise == 100_000
    assert session.get(PaymentAgreement, offer["id"]).status == "completed"
    assert session.scalar(select(AuditLog).where(
        AuditLog.action == "adjustment.early_discount_applied"))


def test_discount_offer_validation(client, session, world):
    url = org(world, f"/invoices/{world.invoice_id}/agreements")
    after_due = client.post(url, json={"kind": "early_discount", "discount_paise": 5_000,
                                       "discount_deadline": day(15)},
                            headers=world.auth("admin"))
    assert after_due.status_code == 400
    too_big = client.post(url, json={"kind": "early_discount", "discount_paise": 100_000,
                                     "discount_deadline": day(5)}, headers=world.auth("admin"))
    assert too_big.status_code == 400
    late_expiry = client.post(url, json={"kind": "early_discount", "discount_paise": 1_000,
                                         "discount_deadline": day(2),
                                         "expires_at": (now() + timedelta(days=9)).isoformat()},
                              headers=world.auth("admin"))
    assert late_expiry.status_code == 400


def test_expired_offer_cannot_be_accepted(client, session, world):
    headers = portal_headers(session, world)
    offer = client.post(org(world, f"/invoices/{world.invoice_id}/agreements"),
                        json={"kind": "extension", "proposed_due_date": day(20)},
                        headers=world.auth("admin")).json()
    session.get(PaymentAgreement, offer["id"]).expires_at = now() - timedelta(minutes=1)
    session.commit()
    response = client.post(f"/api/v1/portal/agreements/{offer['id']}/accept", headers=headers)
    assert response.status_code == 409
    # The refused request is rolled back; the reminder job persists the expiry.
    assert session.get(PaymentAgreement, offer["id"]).status != "accepted"
    from app.services.reminders import run_all
    run_all(session)
    assert session.get(PaymentAgreement, offer["id"]).status == "expired"


def test_cancellation_rules(client, session, world):
    headers, proposal = instalment_plan(client, session, world)
    # Staff may not cancel a customer's proposal; the customer may withdraw it.
    assert client.post(org(world, f"/agreements/{proposal['id']}/cancel"),
                       json={"reason": "x"}, headers=world.auth("staff")).status_code == 403
    withdrawn = client.post(f"/api/v1/portal/agreements/{proposal['id']}/cancel",
                            json={"reason": "Will pay in full"}, headers=headers)
    assert withdrawn.status_code == 200 and withdrawn.json()["status"] == "cancelled"
    second = customer_proposes(client, headers, world.invoice_id, proposed_due_date=day(30))
    activate(client, world, second.json()["id"])
    cancelled = client.post(org(world, f"/agreements/{second.json()['id']}/cancel"),
                            json={"reason": "Customer breached terms"},
                            headers=world.auth("owner"))
    assert cancelled.status_code == 200
    rows = session.scalars(select(InstalmentSchedule).where(
        InstalmentSchedule.agreement_id == second.json()["id"])).all()
    assert [r.status for r in rows] == ["cancelled"]
    assert cancelled.json()["cancelled_by"] == str(world.users["owner"])


def test_payment_links_prevent_duplicate_collection(client, session, world, razorpay):
    from app.services.payment_links import process_cancel_request
    url = org(world, f"/invoices/{world.invoice_id}/payment-link")
    first = client.post(url, headers=world.auth("staff"))
    assert first.status_code == 200, first.text
    first_link = first.json()["link"]
    assert first_link["amount_paise"] == 100_000 and first_link["purpose"] == "invoice"
    again = client.post(url, headers=world.auth("staff"))
    assert again.json()["link"]["id"] == first_link["id"] and len(razorpay.links) == 1

    headers, proposal = instalment_plan(client, session, world)
    activate(client, world, proposal["id"])
    # Activating the agreement retires the full-invoice link; the outbox cancels it at Razorpay.
    stored = session.get(RazorpayPaymentLink, first_link["id"])
    assert stored.status == "cancel_pending"
    process_cancel_request(session, stored.id, client_factory=razorpay)
    assert session.get(RazorpayPaymentLink, first_link["id"]).status == "cancelled"
    assert razorpay.links[stored.provider_link_id]["status"] == "cancelled"
    assert client.post(url, headers=world.auth("staff")).status_code == 409
    rows = session.scalars(select(InstalmentSchedule).where(
        InstalmentSchedule.agreement_id == proposal["id"]).order_by(
        InstalmentSchedule.sequence)).all()
    pay(session, world, 10_000)
    link = client.post(f"/api/v1/portal/instalments/{rows[0].id}/payment-link", headers=headers)
    assert link.status_code == 200, link.text
    assert link.json()["amount_paise"] == 23_333 and link.json()["purpose"] == "instalment"
    created = [entry for entry in razorpay.links.values() if entry["status"] == "created"]
    assert len(created) == 1 and created[0]["notes"]["instalment_id"] == str(rows[0].id)
    # A different instalment replaces the live link (old one retired), never two live links.
    second = client.post(org(world, f"/instalments/{rows[1].id}/payment-link"),
                         headers=world.auth("staff"))
    assert second.status_code == 200, second.text
    assert second.json()["link"]["purpose"] == "instalment"
    old = session.scalar(select(RazorpayPaymentLink).where(
        RazorpayPaymentLink.instalment_id == rows[0].id))
    assert old.status == "cancel_pending"
    # Database backstop: two collectable links for one invoice cannot coexist.
    with pytest.raises(IntegrityError), session.begin_nested():
        session.add(RazorpayPaymentLink(organization_id=world.org_id,
                                        invoice_id=world.invoice_id, amount_paise=10_000,
                                        provider_link_id=f"plink_{uuid4().hex}",
                                        url="https://x", status="created"))
        session.flush()
    cancel = client.post(org(world, f"/payment-links/{second.json()['link']['id']}/cancel"),
                         headers=world.auth("accountant"))
    assert cancel.status_code == 200 and cancel.json()["status"] == "cancel_pending"
    # Paid instalment links settle the instalment through the normal allocation path.
    assert client.post(org(world, f"/instalments/{rows[1].id}/payment-link"),
                       headers=world.auth("staff")).status_code == 200


def test_payment_links_unconfigured(client, session, world):
    response = client.post(org(world, f"/invoices/{world.invoice_id}/payment-link"),
                           headers=world.auth("staff"))
    assert response.status_code == 503


def test_agreement_tenant_isolation(client, session, world):
    _, proposal = instalment_plan(client, session, world)
    foreign = f"/api/v1/organizations/{world.other_org_id}/agreements/{proposal['id']}"
    assert client.get(foreign, headers=world.foreign_auth()).status_code == 404
    assert client.post(f"{foreign}/approve", headers=world.foreign_auth()).status_code == 404
    other = portal_headers(session, world, customer_id=world.other_customer_id)
    assert client.get(f"/api/v1/portal/agreements/{proposal['id']}",
                      headers=other).status_code == 404
    assert client.post(f"/api/v1/portal/agreements/{proposal['id']}/reject",
                       json={"reason": "x"}, headers=other).status_code == 404
    assert client.get("/api/v1/portal/agreements", headers=other).json()["items"] == []


def test_resolution_history(client, session, world):
    headers, proposal = instalment_plan(client, session, world)
    client.post(f"/api/v1/portal/invoices/{world.invoice_id}/disputes",
                json={"reason": "Late approval", "category": "approval_delay"}, headers=headers)
    activate(client, world, proposal["id"])
    history = client.get(f"/api/v1/portal/invoices/{world.invoice_id}/resolution-history",
                         headers=headers)
    assert history.status_code == 200
    body = history.json()
    assert body["invoice"]["active_agreement_id"] == proposal["id"]
    assert len(body["disputes"]) == 1 and len(body["agreements"]) == 1
    assert len(body["instalments"]) == 3
