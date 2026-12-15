"""Celery tasks for Phase 4 reminders and notification delivery.

Each task opens its own transaction; idempotency comes from notification dedupe keys and
row locks, so overlapping or retried runs never duplicate reminders.
"""

import logging

from sqlalchemy.orm import Session

from app.worker import celery_app

logger = logging.getLogger(__name__)


def _session() -> Session:
    from app.db.session import get_engine
    return Session(get_engine())


@celery_app.task(name="cashbridge.reminders.run", autoretry_for=(Exception,),
                 retry_backoff=True, retry_jitter=True, max_retries=3)
def run_reminders() -> dict:
    from app.services.reminders import run_all
    with _session() as session, session.begin():
        report = run_all(session)
    return {"created": report.created, "expired_offers": report.expired_offers,
            "missed_instalments": report.missed_instalments}


@celery_app.task(name="cashbridge.notifications.deliver_email", autoretry_for=(Exception,),
                 retry_backoff=True, retry_jitter=True, max_retries=3)
def deliver_email() -> dict:
    from app.services.notifications import deliver_pending_emails
    with _session() as session, session.begin():
        return deliver_pending_emails(session)
