"""Webhook ingestion: persist the verified event and its outbox record atomically."""

import hashlib
import json
from dataclasses import dataclass
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models import RazorpayPaymentLink, WebhookEvent
from app.services.outbox import TOPIC_RAZORPAY_WEBHOOK, enqueue
from app.services.payment_links import ClientFactory, PaymentLinkNotFound
from app.services.payment_processing import SYNC_EVENT, extract_payment_id


class InvalidPayload(ValueError):
    pass


@dataclass(frozen=True)
class IngestResult:
    webhook_event_id: UUID | None
    duplicate: bool


def ingest_event(session: Session, *, provider: str, provider_event_id: str, body: dict,
                 organization_id: UUID | None = None) -> IngestResult:
    """Insert event + outbox in the caller's transaction. Duplicates insert nothing."""
    event_type = body.get("event")
    if not isinstance(event_type, str) or not event_type:
        raise InvalidPayload("Missing event type")
    inserted = session.execute(
        insert(WebhookEvent).values(provider=provider, provider_event_id=provider_event_id[:150],
                                    payload=body, status="received", event_type=event_type[:100],
                                    provider_payment_id=extract_payment_id(body),
                                    organization_id=organization_id)
        .on_conflict_do_nothing(index_elements=["provider", "provider_event_id"])
        .returning(WebhookEvent.id)).scalar()
    if inserted is None:
        existing = session.scalar(select(WebhookEvent.id).where(
            WebhookEvent.provider == provider,
            WebhookEvent.provider_event_id == provider_event_id[:150]))
        return IngestResult(existing, True)
    enqueue(session, TOPIC_RAZORPAY_WEBHOOK, inserted,
            {"webhook_event_id": str(inserted), "event_type": event_type})
    return IngestResult(inserted, False)


def ingest_razorpay_webhook(session: Session, raw_body: bytes, event_id_header: str | None
                            ) -> IngestResult:
    """Call only after the signature over raw_body has been verified."""
    try:
        body = json.loads(raw_body)
    except (ValueError, UnicodeDecodeError) as exc:
        raise InvalidPayload("Body is not JSON") from exc
    if not isinstance(body, dict):
        raise InvalidPayload("Body must be a JSON object")
    event_id = (event_id_header or "").strip()
    if not event_id:
        # Razorpay sends X-Razorpay-Event-Id; fall back to a content hash for signed fixtures.
        event_id = "sha256:" + hashlib.sha256(raw_body).hexdigest()
    return ingest_event(session, provider="razorpay", provider_event_id=event_id, body=body)


def queue_link_sync(session: Session, organization_id: UUID, link_id: UUID,
                    client_factory: ClientFactory) -> IngestResult:
    """Fetch the link from the Razorpay API and queue a sync event through the same pipeline."""
    link = session.scalar(select(RazorpayPaymentLink)
                          .where(RazorpayPaymentLink.organization_id == organization_id,
                                 RazorpayPaymentLink.id == link_id))
    if link is None:
        raise PaymentLinkNotFound("Payment link not found")
    with client_factory() as client:
        data = client.fetch_payment_link(link.provider_link_id)
    if data.get("id") != link.provider_link_id:
        raise InvalidPayload("Razorpay returned a different payment link")
    captured = sorted(p.get("payment_id", "") for p in data.get("payments") or []
                      if p.get("status") == "captured")
    fingerprint = hashlib.sha256(json.dumps([data.get("status"), data.get("amount_paid"), captured])
                                 .encode()).hexdigest()[:32]
    body = {"event": SYNC_EVENT, "payload": {"payment_link": {"entity": data}}}
    return ingest_event(session, provider="razorpay_sync",
                        provider_event_id=f"sync:{link.provider_link_id}:{fingerprint}",
                        body=body, organization_id=organization_id)
