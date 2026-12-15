"""In-app notifications, preferences and optional SMTP email delivery.

Every notification carries a dedupe key unique per organization, so scheduled reminder scans
can run any number of times (or concurrently) without duplicating reminders.
"""

import logging
import smtplib
from email.message import EmailMessage
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import Customer, Notification, NotificationPreference, User
from app.services.common import now

logger = logging.getLogger(__name__)
MAX_EMAIL_ATTEMPTS = 5


def preference_for(session: Session, organization_id: UUID, category: str, *,
                   user_id: UUID | None = None,
                   customer_id: UUID | None = None) -> tuple[bool, bool]:
    """Return (in_app, email). Defaults: in-app on, email off (no paid service required)."""
    if user_id is None and customer_id is None:
        return True, False
    statement = select(NotificationPreference).where(
        NotificationPreference.organization_id == organization_id,
        NotificationPreference.category == category)
    statement = statement.where(NotificationPreference.user_id == user_id if user_id
                                else NotificationPreference.customer_id == customer_id)
    preference = session.scalar(statement)
    if preference is None:
        return True, False
    return preference.in_app, preference.email


def notify(session: Session, organization_id: UUID, *, recipient_type: str, category: str,
           title: str, body: str, dedupe_key: str, user_id: UUID | None = None,
           customer_id: UUID | None = None, entity_type: str | None = None,
           entity_id: UUID | None = None) -> bool:
    """Insert once per dedupe key. Returns True when a new notification was created."""
    in_app, email = preference_for(session, organization_id, category, user_id=user_id,
                                   customer_id=customer_id)
    if not in_app and not email:
        return False
    current = now()
    statement = insert(Notification).values(
        id=uuid4(), organization_id=organization_id, recipient_type=recipient_type,
        user_id=user_id, customer_id=customer_id, category=category, title=title[:200], body=body,
        entity_type=entity_type, entity_id=entity_id, dedupe_key=dedupe_key[:200],
        email_status="pending" if email else "not_requested", email_attempts=0,
        created_at=current, updated_at=current,
    ).on_conflict_do_nothing(constraint="uq_notifications_org_dedupe").returning(Notification.id)
    return session.execute(statement).first() is not None


def notify_event(session: Session, organization_id: UUID, *, category: str, title: str,
                 body: str, entity_type: str, entity_id: UUID, customer_id: UUID | None = None,
                 user_id: UUID | None = None, organization_wide: bool = False) -> None:
    """One-off workflow event notifications (each event is unique by construction)."""
    event = uuid4().hex
    if customer_id is not None:
        notify(session, organization_id, recipient_type="customer", customer_id=customer_id,
               category=category, title=title, body=body, entity_type=entity_type,
               entity_id=entity_id, dedupe_key=f"{category}:{entity_id}:{event}:c")
    if user_id is not None:
        notify(session, organization_id, recipient_type="user", user_id=user_id,
               category=category, title=title, body=body, entity_type=entity_type,
               entity_id=entity_id, dedupe_key=f"{category}:{entity_id}:{event}:u")
    if organization_wide:
        notify(session, organization_id, recipient_type="organization", category=category,
               title=title, body=body, entity_type=entity_type, entity_id=entity_id,
               dedupe_key=f"{category}:{entity_id}:{event}:o")


def set_preference(session: Session, organization_id: UUID, category: str, in_app: bool,
                   email: bool, *, user_id: UUID | None = None,
                   customer_id: UUID | None = None) -> NotificationPreference:
    statement = select(NotificationPreference).where(
        NotificationPreference.organization_id == organization_id,
        NotificationPreference.category == category)
    statement = statement.where(NotificationPreference.user_id == user_id if user_id
                                else NotificationPreference.customer_id == customer_id)
    preference = session.scalar(statement.with_for_update())
    if preference is None:
        preference = NotificationPreference(organization_id=organization_id, user_id=user_id,
                                            customer_id=customer_id, category=category)
        session.add(preference)
    preference.in_app = in_app
    preference.email = email
    session.flush()
    return preference


def deliver_pending_emails(session: Session, batch_size: int = 100) -> dict[str, int]:
    """Send pending emails over SMTP when configured; otherwise mark them skipped."""
    settings = get_settings()
    pending = session.scalars(select(Notification).where(Notification.email_status == "pending")
                              .order_by(Notification.created_at).limit(batch_size)
                              .with_for_update(skip_locked=True)).all()
    counts = {"sent": 0, "skipped": 0, "failed": 0}
    for notification in pending:
        address = None
        if notification.customer_id:
            address = session.scalar(select(Customer.email).where(
                Customer.organization_id == notification.organization_id,
                Customer.id == notification.customer_id))
        elif notification.user_id:
            address = session.scalar(select(User.email).where(User.id == notification.user_id))
        if not settings.email_enabled or not settings.smtp_host or not settings.email_from \
                or not address:
            notification.email_status = "skipped"
            counts["skipped"] += 1
            continue
        notification.email_attempts += 1
        message = EmailMessage()
        message["From"] = settings.email_from
        message["To"] = address
        message["Subject"] = notification.title
        message.set_content(notification.body)
        try:
            with smtplib.SMTP(settings.smtp_host, settings.smtp_port, timeout=10) as smtp:
                if settings.smtp_use_tls:
                    smtp.starttls()
                if settings.smtp_username and settings.smtp_password:
                    smtp.login(settings.smtp_username, settings.smtp_password.get_secret_value())
                smtp.send_message(message)
            notification.email_status = "sent"
            counts["sent"] += 1
        except (OSError, smtplib.SMTPException):
            logger.warning("Email delivery failed", extra={"error_category": "smtp"})
            if notification.email_attempts >= MAX_EMAIL_ATTEMPTS:
                notification.email_status = "failed"
            counts["failed"] += 1
    session.flush()
    return counts
