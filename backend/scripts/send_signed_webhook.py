"""SIMULATED webhook delivery for authorized local testing.

Signs a JSON fixture with RAZORPAY_WEBHOOK_SECRET and POSTs it to the local endpoint.
This is NOT a delivery from Razorpay; it exercises the same verification and pipeline.

Usage (from backend/):
  python -m scripts.send_signed_webhook tests/fixtures/razorpay/payment_link_paid.json \
      --set plink=plink_XXXX --set pay=pay_SIM1 --set amount=10000 --set paid=10000
"""

import argparse
import json
import uuid
from pathlib import Path

import httpx

from app.core.config import get_settings
from app.integrations.razorpay.signature import compute_signature


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("fixture")
    parser.add_argument("--url", default=None)
    parser.add_argument("--set", action="append", default=[],
                        help="Replace {{name}} placeholders: name=value")
    parser.add_argument("--event-id", default=None)
    args = parser.parse_args()
    settings = get_settings()
    secret = settings.razorpay_webhook_secret
    if secret is None or not secret.get_secret_value():
        raise SystemExit("RAZORPAY_WEBHOOK_SECRET is not configured")
    text = Path(args.fixture).read_text()
    for item in args.set:
        name, value = item.split("=", 1)
        text = text.replace("{{" + name + "}}", value)
    raw = json.dumps(json.loads(text), separators=(",", ":")).encode()
    url = args.url or f"{settings.backend_url}/api/v1/webhooks/razorpay"
    event_id = args.event_id or f"sim_{uuid.uuid4().hex}"
    response = httpx.post(url, content=raw, timeout=10, headers={
        "Content-Type": "application/json", "X-Razorpay-Event-Id": event_id,
        "X-Razorpay-Signature": compute_signature(raw, secret.get_secret_value())})
    print(f"SIMULATED webhook {event_id}: HTTP {response.status_code} "
          f"{response.headers.get('X-CashBridge-Webhook', '')}")
    return 0 if response.status_code == 204 else 1


if __name__ == "__main__":
    raise SystemExit(main())
