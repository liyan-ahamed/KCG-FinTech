"""Report Razorpay Test Mode configuration without revealing any secret value.

Usage (from backend/): python -m scripts.razorpay_check [--connect]
--connect performs one authenticated read-only API call (lists one payment link).
"""

import sys

from app.core.config import get_settings
from app.integrations.razorpay.client import RazorpayClient, RazorpayError


def main() -> int:
    settings = get_settings()
    credentials = settings.razorpay_credentials()
    secret = settings.razorpay_webhook_secret
    print("Razorpay configuration (values hidden):")
    if credentials is None:
        print("  API keys: MISSING - set RAZORPAY_KEY_ID and RAZORPAY_KEY_SECRET (Test Mode).")
    else:
        mode = "Test Mode" if credentials[0].startswith("rzp_test_") else "NOT TEST MODE (refused)"
        print(f"  API keys: present, key prefix indicates {mode}")
    if secret is None or not secret.get_secret_value():
        print("  Webhook secret: MISSING - set RAZORPAY_WEBHOOK_SECRET to the secret entered in "
              "Dashboard > Settings > Webhooks. The webhook endpoint returns 503 until set.")
    else:
        print("  Webhook secret: present")
    print(f"  Webhook URL to register: <public HTTPS origin>/api/v1/webhooks/razorpay "
          f"(local backend: {settings.backend_url}/api/v1/webhooks/razorpay is not reachable "
          "by Razorpay without a public HTTPS tunnel)")
    print("  Events: payment_link.paid, payment_link.partially_paid, payment_link.cancelled, "
          "payment_link.expired, payment.captured, refund.processed")
    if "--connect" in sys.argv and credentials is not None:
        try:
            with RazorpayClient(settings) as client:
                client.verify_credentials()
            print("  API connectivity: OK (authenticated read-only request succeeded)")
        except RazorpayError as exc:
            print(f"  API connectivity: FAILED ({type(exc).__name__})")
            return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
