"""Celery tasks. Tasks carry only outbox IDs; event data stays in PostgreSQL."""

from uuid import UUID

from app.db.session import get_session_factory
from app.models import OutboxEvent
from app.services.outbox import dispatch_pending, process_event
from app.services.payment_processing import build_handlers
from app.worker import celery_app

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
