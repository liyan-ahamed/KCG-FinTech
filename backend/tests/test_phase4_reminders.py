"""Celery reminder scans: idempotency, preferences, missed instalments, offers, email."""

from datetime import timedelta

from sqlalchemy import func, select

from app.models import Invoice, Notification, PaymentAgreement
from app.services.common import business_today, now
from app.services.notifications import deliver_pending_emails, set_preference
from app.services.reminders import run_all
from tests.conftest import portal_headers


def count(session, category, **filters):
    statement = select(func.count()).select_from(Notification).where(
        Notification.category == category)
    for key, value in filters.items():
        statement = statement.where(getattr(Notification, key) == value)
    return session.scalar(statement)


def set_due(session, invoice_id, offset):
    session.get(Invoice, invoice_id).due_date = business_today() + timedelta(days=offset)
    session.flush()


def test_upcoming_reminders_are_idempotent(session, world):
    set_due(session, world.invoice_id, 2)
    run_all(session)
    run_all(session)
    assert count(session, "invoice_upcoming", entity_id=world.invoice_id) == 1
    assert count(session, "invoice_upcoming", entity_id=world.second_invoice_id) == 0


def test_overdue_stages_and_dispute_pause(client, session, world):
    set_due(session, world.invoice_id, -8)
    set_due(session, world.second_invoice_id, -8)
    client.post(f"/api/v1/portal/invoices/{world.second_invoice_id}/disputes",
                json={"reason": "Damaged goods", "category": "quality_issue"},
                headers=portal_headers(session, world))
    run_all(session)
    run_all(session)
    assert count(session, "invoice_overdue", entity_id=world.invoice_id,
                 recipient_type="customer") == 1
    assert count(session, "invoice_overdue", entity_id=world.invoice_id,
                 recipient_type="organization") == 1
    assert count(session, "invoice_overdue", entity_id=world.second_invoice_id) == 0
    # The next stage produces exactly one more reminder per recipient.
    run_all(session, today=business_today() + timedelta(days=7))
    assert count(session, "invoice_overdue", entity_id=world.invoice_id,
                 recipient_type="customer") == 2


def test_customer_preferences_are_respected(session, world):
    set_preference(session, world.org_id, "invoice_upcoming", False, False,
                   customer_id=world.customer_id)
    set_due(session, world.invoice_id, 1)
    run_all(session)
    assert count(session, "invoice_upcoming") == 0
    set_preference(session, world.org_id, "invoice_upcoming", True, True,
                   customer_id=world.customer_id)
    run_all(session)
    created = session.scalar(select(Notification).where(
        Notification.category == "invoice_upcoming", Notification.entity_id == world.invoice_id))
    assert created.email_status == "pending"
    # No paid service: with email disabled, pending emails are marked skipped, not sent.
    assert deliver_pending_emails(session)["skipped"] >= 1
    assert created.email_status == "skipped"


def test_preferences_api(client, session, world):
    headers = portal_headers(session, world)
    update = client.put("/api/v1/portal/notification-preferences", headers=headers,
                        json={"preferences": [{"category": "instalment_upcoming",
                                               "in_app": True, "email": True}]})
    assert update.status_code == 200
    item = next(p for p in update.json()["preferences"] if p["category"] == "instalment_upcoming")
    assert item["email"] is True
    staff = client.get(f"/api/v1/organizations/{world.org_id}/notification-preferences",
                       headers=world.auth("staff")).json()
    assert all(p["in_app"] and not p["email"] for p in staff["preferences"])


def test_instalment_upcoming_and_missed(client, session, world):
    headers = portal_headers(session, world)
    proposal = client.post(f"/api/v1/portal/invoices/{world.invoice_id}/agreements",
                           json={"kind": "instalment", "instalment_count": 2,
                                 "first_due_date": str(business_today() + timedelta(days=2))},
                           headers=headers).json()
    client.post(f"/api/v1/organizations/{world.org_id}/agreements/{proposal['id']}/approve",
                headers=world.auth("admin"))
    set_due(session, world.invoice_id, -30)  # invoice reminders pause under the agreement
    report = run_all(session)
    assert count(session, "instalment_upcoming") == 1
    assert count(session, "invoice_overdue") == 0
    later = business_today() + timedelta(days=5)
    report = run_all(session, today=later)
    run_all(session, today=later)
    session.commit()  # the API client rolls back uncommitted work after each request
    assert report.missed_instalments == 1
    assert count(session, "instalment_missed", recipient_type="customer") == 1
    assert count(session, "instalment_missed", recipient_type="organization") == 1
    missed = client.get(f"/api/v1/organizations/{world.org_id}/instalments",
                        params={"status": "missed"}, headers=world.auth("staff")).json()
    assert len(missed["items"]) == 1
    notifications = client.get("/api/v1/portal/notifications", headers=headers).json()["items"]
    assert {n["category"] for n in notifications} >= {"instalment_upcoming", "instalment_missed"}
    read = client.post(f"/api/v1/portal/notifications/{notifications[0]['id']}/read",
                       headers=headers)
    assert read.json()["read_at"] is not None
    staff = client.get(f"/api/v1/organizations/{world.org_id}/notifications",
                       params={"unread": True}, headers=world.auth("staff")).json()["items"]
    assert any(n["category"] == "instalment_missed" for n in staff)


def test_missed_commitment_notification(client, session, world):
    headers = portal_headers(session, world)
    proposal = client.post(f"/api/v1/portal/invoices/{world.invoice_id}/agreements",
                           json={"kind": "commitment", "amount_paise": 40_000,
                                 "proposed_due_date": str(business_today() + timedelta(1))},
                           headers=headers).json()
    client.post(f"/api/v1/organizations/{world.org_id}/agreements/{proposal['id']}/approve",
                headers=world.auth("owner"))
    run_all(session, today=business_today() + timedelta(days=3))
    assert count(session, "commitment_missed", recipient_type="organization") == 1


def test_discount_lapses_when_deadline_passes(client, session, world):
    offer = client.post(f"/api/v1/organizations/{world.org_id}/invoices/{world.invoice_id}"
                        "/agreements",
                        json={"kind": "early_discount", "discount_paise": 2_000,
                              "discount_deadline": str(business_today() + timedelta(days=2)),
                              "expires_at": (now() + timedelta(hours=12)).isoformat()},
                        headers=world.auth("admin")).json()
    client.post(f"/api/v1/portal/agreements/{offer['id']}/accept",
                headers=portal_headers(session, world))
    run_all(session, today=business_today() + timedelta(days=4))
    agreement = session.get(PaymentAgreement, offer["id"])
    assert agreement.status == "cancelled" and "not met" in agreement.cancel_reason


def test_offer_expiry_warning_and_expiration(client, session, world):
    offer = client.post(f"/api/v1/organizations/{world.org_id}/invoices/{world.invoice_id}"
                        "/agreements",
                        json={"kind": "extension",
                              "proposed_due_date": str(business_today() + timedelta(days=20)),
                              "expires_at": (now() + timedelta(hours=3)).isoformat()},
                        headers=world.auth("admin")).json()
    run_all(session)
    run_all(session)
    assert count(session, "offer_expiring", recipient_type="customer") == 1
    assert count(session, "offer_expiring", recipient_type="organization") == 0
    session.get(PaymentAgreement, offer["id"]).expires_at = now() - timedelta(minutes=1)
    session.flush()
    report = run_all(session)
    assert report.expired_offers == 1
    assert session.get(PaymentAgreement, offer["id"]).status == "expired"


def test_celery_tasks_and_schedule_registered():
    from app import tasks  # noqa: F401
    from app.worker import celery_app
    assert {"cashbridge.reminders.run", "cashbridge.notifications.deliver_email"} <= set(
        celery_app.tasks)
    assert {entry["task"] for entry in celery_app.conf.beat_schedule.values()} == {
        "cashbridge.reminders.run", "cashbridge.notifications.deliver_email",
        "cashbridge.dispatch_outbox"}
