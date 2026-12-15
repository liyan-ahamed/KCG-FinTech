from celery import Celery
from celery.signals import setup_logging, worker_process_init

from app.core.config import get_settings

settings = get_settings()
broker = settings.celery_broker_url or settings.redis_url
celery_app = Celery("cashbridge", broker=broker.get_secret_value(),
                    backend=settings.redis_url.get_secret_value(), include=["app.tasks"])
celery_app.conf.update(
    task_serializer="json", accept_content=["json"], result_serializer="json",
    broker_connection_retry_on_startup=True, result_expires=300,
    broker_connection_timeout=3, timezone=settings.business_timezone,
    # Redelivery on worker loss; PostgreSQL outbox recovery covers anything Redis drops.
    task_acks_late=True, task_reject_on_worker_lost=True, worker_prefetch_multiplier=1,
    task_ignore_result=True,
    beat_schedule={
        "dispatch-outbox": {"task": "cashbridge.dispatch_outbox",
                            "schedule": settings.outbox_dispatch_interval_seconds},
        # Idempotent scans; running more often never duplicates reminders.
        "reminders-hourly": {"task": "cashbridge.reminders.run", "schedule": 3600.0},
        "email-delivery": {"task": "cashbridge.notifications.deliver_email", "schedule": 300.0},
    },
)


@celery_app.task(name="cashbridge.infrastructure_ping", ignore_result=False)
def infrastructure_ping() -> str:
    """Harmless worker diagnostic; no database or business state is touched."""
    return "ok"


@setup_logging.connect(weak=False)
def setup_worker_logging(**kwargs):
    from app.core.logging import configure_logging
    configure_logging(settings.log_level, service="cashbridge-worker")


@worker_process_init.connect(weak=False)
def setup_worker_tracing(**kwargs):
    from app.core.telemetry import configure_telemetry
    configure_telemetry(celery_app=celery_app)
