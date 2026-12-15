"""Minimal Razorpay Payment Links client. Test keys are used outside production."""

from dataclasses import dataclass

import httpx

from app.core.config import get_settings


class RazorpayUnavailable(Exception):
    pass


@dataclass(frozen=True)
class ProviderLink:
    id: str
    url: str
    status: str


class RazorpayClient:
    def __init__(self, key_id: str, key_secret: str, base_url: str):
        self._auth = (key_id, key_secret)
        self._base_url = base_url.rstrip("/")

    @classmethod
    def from_settings(cls) -> "RazorpayClient":
        settings = get_settings()
        if settings.environment == "production":
            key_id, secret = settings.razorpay_key_id, settings.razorpay_key_secret
        else:
            key_id, secret = settings.razorpay_test_key_id, settings.razorpay_test_key_secret
        if not key_id or not secret or not key_id.get_secret_value():
            raise RazorpayUnavailable("Payment links are not configured")
        return cls(key_id.get_secret_value(), secret.get_secret_value(),
                   settings.razorpay_api_base_url)

    def _post(self, path: str, payload: dict | None = None) -> dict:
        try:
            response = httpx.post(f"{self._base_url}{path}", json=payload or {}, auth=self._auth,
                                  timeout=10)
        except httpx.HTTPError as exc:
            raise RazorpayUnavailable("Payment provider unreachable") from exc
        if response.status_code >= 400:
            raise RazorpayUnavailable(f"Payment provider rejected the request "
                                      f"({response.status_code})")
        return response.json()

    def create_payment_link(self, *, amount_paise: int, reference_id: str, description: str,
                            customer: dict, expire_by: int, notes: dict) -> ProviderLink:
        body = self._post("/payment_links", {
            "amount": amount_paise, "currency": "INR", "accept_partial": False,
            "reference_id": reference_id, "description": description[:2048],
            "customer": {key: value for key, value in customer.items() if value},
            "notify": {"sms": False, "email": False}, "reminder_enable": False,
            "expire_by": expire_by, "notes": notes,
        })
        return ProviderLink(id=body["id"], url=body["short_url"], status=body["status"])

    def cancel_payment_link(self, provider_link_id: str) -> str:
        return self._post(f"/payment_links/{provider_link_id}/cancel").get("status", "cancelled")


def get_client() -> RazorpayClient:
    return RazorpayClient.from_settings()
