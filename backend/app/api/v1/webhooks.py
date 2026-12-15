"""POST /api/v1/webhooks/razorpay: verify, persist event + outbox atomically, then 204."""

import logging

from fastapi import APIRouter, BackgroundTasks, Header, HTTPException, Request, Response
from starlette.concurrency import run_in_threadpool

from app.core.config import get_settings
from app.db.session import new_session
from app.integrations.razorpay.signature import verify_webhook_signature
from app.services.webhooks import InvalidPayload, ingest_razorpay_webhook

router = APIRouter(prefix="/webhooks", tags=["webhooks"])
logger = logging.getLogger(__name__)
MAX_BODY_BYTES = 1_000_000


def _persist(raw_body: bytes, event_id: str | None):
    with new_session() as session:
        result = ingest_razorpay_webhook(session, raw_body, event_id)
        session.commit()  # acknowledgment is sent only after this commit succeeds
        return result


def kick_dispatch() -> None:
    """Best effort low-latency dispatch. The periodic dispatcher covers any failure here."""
    try:
        from app.db.session import get_session_factory
        from app.services.outbox import dispatch_pending
        from app.tasks import celery_publisher
        dispatch_pending(get_session_factory(), celery_publisher, limit=20)
    except Exception as exc:  # noqa: BLE001 - best effort; periodic dispatcher recovers
        logger.warning("Immediate outbox dispatch skipped",
                       extra={"error_category": type(exc).__name__})


@router.post("/razorpay", status_code=204)
async def razorpay_webhook(request: Request, background: BackgroundTasks,
                           x_razorpay_signature: str | None = Header(default=None),
                           x_razorpay_event_id: str | None = Header(default=None)) -> Response:
    secret = get_settings().razorpay_webhook_secret
    if secret is None or not secret.get_secret_value():
        logger.error("RAZORPAY_WEBHOOK_SECRET is not configured",
                     extra={"error_category": "configuration"})
        raise HTTPException(status_code=503, detail="Webhook receiver is not configured")
    raw_body = await request.body()
    if len(raw_body) > MAX_BODY_BYTES:
        raise HTTPException(status_code=413, detail="Payload too large")
    if not verify_webhook_signature(raw_body, x_razorpay_signature, secret.get_secret_value()):
        logger.warning("Rejected webhook with invalid signature",
                       extra={"error_category": "invalid_signature"})
        raise HTTPException(status_code=401, detail="Invalid signature")
    try:
        result = await run_in_threadpool(_persist, raw_body, x_razorpay_event_id)
    except InvalidPayload:
        raise HTTPException(status_code=400, detail="Invalid webhook payload")
    if not result.duplicate:
        background.add_task(kick_dispatch)
    return Response(status_code=204,
                    headers={"X-CashBridge-Webhook": "duplicate" if result.duplicate
                             else "accepted"})
