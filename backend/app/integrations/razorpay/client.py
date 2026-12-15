"""Minimal Razorpay REST client. Test Mode keys only; secrets are never logged."""

import logging
from typing import Any, Self

import httpx

from app.core.config import Settings, get_settings

logger = logging.getLogger(__name__)


class RazorpayError(Exception):
    """Base error. `retryable` tells the outbox whether to back off and retry."""

    retryable = True


class RazorpayNotConfigured(RazorpayError):
    retryable = False


class RazorpayUnavailable(RazorpayError):
    retryable = True


class RazorpayRequestError(RazorpayError):
    retryable = False

    def __init__(self, status_code: int, description: str):
        super().__init__(f"Razorpay rejected request ({status_code}): {description}")
        self.status_code = status_code
        self.description = description


def ensure_test_mode(key_id: str) -> None:
    if not key_id.startswith("rzp_test_"):
        raise RazorpayNotConfigured("Only Razorpay Test Mode keys (rzp_test_...) are permitted")


class RazorpayClient:
    def __init__(self, settings: Settings | None = None,
                 transport: httpx.BaseTransport | None = None):
        settings = settings or get_settings()
        credentials = settings.razorpay_credentials()
        if credentials is None:
            raise RazorpayNotConfigured("RAZORPAY_KEY_ID and RAZORPAY_KEY_SECRET are not set")
        ensure_test_mode(credentials[0])
        self._http = httpx.Client(base_url=settings.razorpay_api_base_url, auth=credentials,
                                  timeout=settings.razorpay_timeout_seconds, transport=transport)

    def close(self) -> None:
        self._http.close()

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def _request(self, method: str, path: str, **kwargs) -> dict[str, Any]:
        try:
            response = self._http.request(method, path, **kwargs)
        except httpx.HTTPError as exc:
            raise RazorpayUnavailable(f"Razorpay unreachable: {type(exc).__name__}") from exc
        if response.status_code >= 500 or response.status_code == 429:
            raise RazorpayUnavailable(f"Razorpay temporary failure ({response.status_code})")
        try:
            body = response.json()
        except ValueError:
            body = {}
        if response.status_code >= 400:
            description = str((body.get("error") or {}).get("description") or "unknown error")
            raise RazorpayRequestError(response.status_code, description[:300])
        return body

    def create_payment_link(self, payload: dict[str, Any]) -> dict[str, Any]:
        return self._request("POST", "/payment_links", json=payload)

    def fetch_payment_link(self, link_id: str) -> dict[str, Any]:
        return self._request("GET", f"/payment_links/{link_id}")

    def find_payment_link_by_reference(self, reference_id: str) -> dict[str, Any] | None:
        body = self._request("GET", "/payment_links", params={"reference_id": reference_id})
        links = body.get("payment_links") or body.get("items") or []
        return links[0] if links else None

    def cancel_payment_link(self, link_id: str) -> dict[str, Any]:
        return self._request("POST", f"/payment_links/{link_id}/cancel")

    def fetch_payment(self, payment_id: str) -> dict[str, Any]:
        return self._request("GET", f"/payments/{payment_id}")

    def verify_credentials(self) -> bool:
        self._request("GET", "/payment_links", params={"count": 1})
        return True


def get_razorpay_client() -> RazorpayClient:
    """Factory indirection so tests can substitute a fake client."""
    return RazorpayClient()
