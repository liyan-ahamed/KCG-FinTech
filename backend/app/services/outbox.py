"""Transactional outbox: PostgreSQL is the durable event store, Redis/Celery only delivers.

Lifecycle: pending -> published -> processed, with retries returning to pending and
exhausted events moving to dead. Dead events remain in PostgreSQL for controlled replay.
"""

import logging
import random
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from uuid import UUID

from sqlalchemy import or_, select, update
from sqlalchemy.orm import Session, sessionmaker

from app.core.config import get_settings
from app.models import OutboxEvent, WebhookEvent

logger = logging.getLogger(__name__)

TOPIC_RAZORPAY_WEBHOOK = "razorpay.webhook"
TOPIC_RAZORPAY_CANCEL_LINK = "razorpay.cancel_link"


class PermanentEventError(Exception):
    """Processing can never succeed without operator action; do not retry."""


class RetryLater(Exception):
    """Processing depends on state that may arrive later (e.g. out-of-order events)."""


def utcnow() -> datetime:
    return datetime.now(UTC)


def enqueue(session: Session, topic: str, aggregate_id: UUID, payload: dict) -> OutboxEvent:
    settings = get_settings()
    event = OutboxEvent(topic=topic, aggregate_id=aggregate_id, payload=payload, status="pending",
                        attempts=0, max_attempts=settings.outbox_max_attempts,
                        next_attempt_at=utcnow())
    session.add(event)
    return event


def backoff_seconds(attempts: int, *, base: float | None = None, cap: float | None = None,
                    rng: Callable[[], float] = random.random) -> float:
    settings = get_settings()
    base = settings.outbox_backoff_base_seconds if base is None else base
    cap = settings.outbox_backoff_cap_seconds if cap is None else cap
    delay = min(cap, base * (2 ** max(attempts - 1, 0)))
    return delay * (0.5 + rng() / 2)  # "equal jitter": between half and full delay


Publisher = Callable[[OutboxEvent], None]


def recover_stale(session: Session, now: datetime | None = None) -> int:
    """Published but never processed (Redis lost the message or a worker died): retry."""
    now = now or utcnow()
    cutoff = now - timedelta(seconds=get_settings().outbox_stale_publish_seconds)
    stale = session.scalars(select(OutboxEvent)
                            .where(OutboxEvent.status == "published",
                                   OutboxEvent.published_at < cutoff)
                            .with_for_update(skip_locked=True).limit(500)).all()
    for event in stale:
        event.attempts += 1
        if event.attempts >= event.max_attempts:
            _mark_dead(session, event, "Delivery not confirmed after maximum attempts")
        else:
            event.status = "pending"
            event.next_attempt_at = now
            event.last_error = "Recovered: published without processing confirmation"
    return len(stale)


def dispatch_pending(factory: sessionmaker[Session] | Callable[[], Session],
                     publish: Publisher, limit: int = 100) -> dict[str, int]:
    """Claim due events with SKIP LOCKED so several dispatchers never double-publish."""
    published = 0
    with factory() as session:
        recovered = recover_stale(session)
        session.commit()
        now = utcnow()
        events = session.scalars(select(OutboxEvent)
                                 .where(OutboxEvent.status == "pending",
                                        OutboxEvent.next_attempt_at <= now)
                                 .order_by(OutboxEvent.next_attempt_at, OutboxEvent.created_at)
                                 .with_for_update(skip_locked=True).limit(limit)).all()
        for event in events:
            try:
                publish(event)
            except Exception as exc:  # noqa: BLE001 - any broker failure leaves event pending
                logger.warning("Outbox publish failed",
                               extra={"error_category": type(exc).__name__})
                break
            event.status = "published"
            event.published_at = utcnow()
            published += 1
        session.commit()
    return {"published": published, "recovered": recovered}


Handler = Callable[[Session, OutboxEvent], None]


def process_event(factory: sessionmaker[Session] | Callable[[], Session], outbox_id: UUID,
                  handlers: dict[str, Handler]) -> str:
    """Process one outbox event exactly once in PostgreSQL terms.

    The outbox row is locked for the whole business transaction, so duplicate deliveries
    serialize and the second sees `processed`. Business writes and the processed marker
    commit atomically; any failure rolls both back and is recorded for retry.
    """
    with factory() as session:
        event = session.scalar(select(OutboxEvent).where(OutboxEvent.id == outbox_id)
                               .with_for_update())
        if event is None:
            return "missing"
        if event.status in ("processed", "dead"):
            session.rollback()
            return event.status
        handler = handlers.get(event.topic)
        try:
            if handler is None:
                raise PermanentEventError(f"No handler for topic {event.topic}")
            handler(session, event)
            event.status = "processed"
            event.processed_at = utcnow()
            event.last_error = None
            session.commit()
            return "processed"
        except Exception as exc:  # noqa: BLE001 - every failure is recorded for retry
            session.rollback()
            error = _safe_error(exc)
            permanent = isinstance(exc, PermanentEventError) or (
                hasattr(exc, "retryable") and not exc.retryable)
            logger.warning("Outbox processing failed", extra={"error_category": type(exc).__name__})
            return _record_failure(factory, outbox_id, error, permanent)


def _safe_error(exc: Exception) -> str:
    return f"{type(exc).__name__}: {str(exc)[:400]}"


def _record_failure(factory, outbox_id: UUID, error: str, permanent: bool) -> str:
    with factory() as session:
        event = session.scalar(select(OutboxEvent).where(OutboxEvent.id == outbox_id)
                               .with_for_update())
        if event is None or event.status in ("processed", "dead"):
            return event.status if event else "missing"
        event.attempts += 1
        event.last_error = error
        if permanent or event.attempts >= event.max_attempts:
            _mark_dead(session, event, error, needs_review=permanent)
            status = "dead"
        else:
            event.status = "pending"
            event.next_attempt_at = utcnow() + timedelta(seconds=backoff_seconds(event.attempts))
            status = "retry"
        session.commit()
        return status


def _mark_dead(session: Session, event: OutboxEvent, error: str, needs_review: bool = False):
    event.status = "dead"
    event.last_error = error[:500]
    if event.topic == TOPIC_RAZORPAY_WEBHOOK:
        session.execute(update(WebhookEvent).where(WebhookEvent.id == event.aggregate_id)
                        .values(status="needs_review" if needs_review else "failed",
                                error=error[:500]))


def replay(session: Session, outbox_id: UUID) -> OutboxEvent:
    """Controlled replay of a dead outbox event, reusing its row and event identity."""
    event = session.scalar(select(OutboxEvent).where(OutboxEvent.id == outbox_id)
                           .with_for_update())
    if event is None:
        raise LookupError("Outbox event not found")
    if event.status != "dead":
        raise ValueError("Only dead outbox events can be replayed")
    event.status = "pending"
    event.attempts = 0
    event.next_attempt_at = utcnow()
    event.last_error = None
    if event.topic == TOPIC_RAZORPAY_WEBHOOK:
        session.execute(update(WebhookEvent).where(WebhookEvent.id == event.aggregate_id,
                                                   or_(WebhookEvent.status == "failed",
                                                       WebhookEvent.status == "needs_review"))
                        .values(status="received", error=None))
    return event


def replay_webhook_event(session: Session, webhook_event_id: UUID) -> OutboxEvent:
    """Replay a failed or needs-review webhook event under the same provider event identity.

    A dead outbox row is reset; if the previous attempt completed with a review outcome,
    a new outbox row is queued for the same webhook event. Financial writes stay idempotent
    because payments are unique by provider payment ID and refunds by provider refund ID.
    """
    webhook = session.scalar(select(WebhookEvent).where(WebhookEvent.id == webhook_event_id)
                             .with_for_update())
    if webhook is None:
        raise LookupError("Webhook event not found")
    if webhook.status not in ("failed", "needs_review"):
        raise ValueError("Only failed or needs-review webhook events can be replayed")
    latest = session.scalar(select(OutboxEvent)
                            .where(OutboxEvent.topic == TOPIC_RAZORPAY_WEBHOOK,
                                   OutboxEvent.aggregate_id == webhook.id)
                            .order_by(OutboxEvent.created_at.desc()).limit(1).with_for_update())
    if latest is not None and latest.status in ("pending", "published"):
        raise ValueError("Webhook event is already queued")
    webhook.status = "received"
    webhook.error = None
    if latest is not None and latest.status == "dead":
        latest.status = "pending"
        latest.attempts = 0
        latest.next_attempt_at = utcnow()
        latest.last_error = None
        return latest
    return enqueue(session, TOPIC_RAZORPAY_WEBHOOK, webhook.id,
                   {"webhook_event_id": str(webhook.id), "replay": True})
