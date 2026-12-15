"""RazorpayClient behaviour against a mocked transport (no network)."""

import httpx
import pytest
from pydantic import SecretStr

from app.core.config import Settings
from app.integrations.razorpay.client import (
    RazorpayClient,
    RazorpayNotConfigured,
    RazorpayRequestError,
    RazorpayUnavailable,
)


def settings(key_id="rzp_test_abc123", secret="s3cret") -> Settings:
    return Settings(_env_file=None, razorpay_key_id=SecretStr(key_id),
                    razorpay_key_secret=SecretStr(secret))


def client_with(handler, **kwargs) -> RazorpayClient:
    return RazorpayClient(settings(**kwargs), transport=httpx.MockTransport(handler))


def test_live_keys_are_refused():
    with pytest.raises(RazorpayNotConfigured, match="Test Mode"):
        RazorpayClient(settings(key_id="rzp_live_abc"))


def test_missing_credentials_refused():
    with pytest.raises(RazorpayNotConfigured):
        RazorpayClient(Settings(_env_file=None))


def test_test_key_fallback_variables():
    configured = Settings(_env_file=None, razorpay_test_key_id=SecretStr("rzp_test_x"),
                          razorpay_test_key_secret=SecretStr("y"))
    assert configured.razorpay_credentials() == ("rzp_test_x", "y")


def test_basic_auth_and_payload_sent():
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["auth"] = request.headers["authorization"]
        seen["path"] = request.url.path
        return httpx.Response(200, json={"id": "plink_1", "status": "created"})

    with client_with(handler) as client:
        assert client.create_payment_link({"amount": 100})["id"] == "plink_1"
    assert seen["auth"].startswith("Basic ") and seen["path"].endswith("/payment_links")


@pytest.mark.parametrize("status,error", [(500, RazorpayUnavailable), (429, RazorpayUnavailable),
                                          (400, RazorpayRequestError)])
def test_error_mapping(status, error):
    def handler(request):
        return httpx.Response(status, json={"error": {"description": "bad"}})

    with client_with(handler) as client, pytest.raises(error):
        client.fetch_payment("pay_1")


def test_network_failure_is_retryable():
    def handler(request):
        raise httpx.ConnectError("down")

    with client_with(handler) as client, pytest.raises(RazorpayUnavailable) as info:
        client.fetch_payment_link("plink_1")
    assert info.value.retryable
