"""Celery tasks.

Outbox tasks carry only outbox IDs; event data stays in PostgreSQL. Phase 4 reminder and
notification tasks open their own transaction; idempotency comes from notification dedupe
keys and row locks, so overlapping or retried runs never duplicate reminders.
"""

import logging
from uuid import UUID

from sqlalchemy.orm import Session

from app.db.session import get_session_factory
from app.models import OutboxEvent
from app.services.outbox import dispatch_pending, process_event
from app.services.payment_processing import build_handlers
from app.worker import celery_app

logger = logging.getLogger(__name__)
PROCESS_TASK = "cashbridge.process_outbox_event"


def celery_publisher(event: OutboxEvent) -> None:
    # retry=False: fail fast when Redis is down; the event stays pending in PostgreSQL.
    celery_app.send_task(PROCESS_TASK, args=[str(event.id)], retry=False)


@celery_app.task(name=PROCESS_TASK)
def process_outbox_event(outbox_id: str) -> str:
    return process_event(get_session_factory(), UUID(outbox_id), build_handlers())


@celery_app.task(name="cashbridge.dispatch_outbox")
def dispatch_outbox() -> dict:
    return dispatch_pending(get_session_factory(), celery_publisher)


def _session() -> Session:
    return get_session_factory()()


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
