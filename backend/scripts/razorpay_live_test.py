"""Genuine Razorpay Test Mode round trip: create, fetch and cancel one payment link.

Test Mode only (rzp_test_ keys are enforced); no money moves and nobody is notified.
Usage (from backend/): python -m scripts.razorpay_live_test
"""

import time
import uuid

from app.integrations.razorpay.client import RazorpayClient


def main() -> int:
    with RazorpayClient() as client:
        reference = f"cb-livecheck-{uuid.uuid4().hex[:12]}"
        created = client.create_payment_link({
            "amount": 100, "currency": "INR", "accept_partial": False,
            "reference_id": reference, "description": "CashBridge Test Mode integration check",
            "expire_by": int(time.time()) + 3600, "notify": {"sms": False, "email": False},
            "reminder_enable": False})
        print(f"created: id={created['id']} status={created['status']} amount={created['amount']}")
        fetched = client.fetch_payment_link(created["id"])
        print(f"fetched: status={fetched['status']} amount_paid={fetched.get('amount_paid')}")
        adopted = client.find_payment_link_by_reference(reference)
        print(f"lookup by reference_id: {'found' if adopted else 'not found'}")
        cancelled = client.cancel_payment_link(created["id"])
        print(f"cancelled: status={cancelled['status']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
