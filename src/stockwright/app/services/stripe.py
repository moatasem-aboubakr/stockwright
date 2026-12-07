"""Minimal Stripe integration: webhook signature verification and REST calls over httpx.

Signature scheme (https://docs.stripe.com/webhooks#verify-manually): the ``Stripe-Signature`` header
carries ``t=<unix seconds>`` and one or more ``v1=<hex>`` entries; ``v1`` is HMAC-SHA256 keyed with the
endpoint secret over ``"<t>.<raw body>"``. Events older than the tolerance (5 minutes) are refused to stop
replays.
"""

from __future__ import annotations

import hashlib
import hmac
import logging
import uuid
from typing import Any
from urllib.parse import quote

import httpx

from stockwright.app.config import Settings
from stockwright.app.errors import AppError, BadRequestError

logger = logging.getLogger(__name__)


def invalid_signature() -> BadRequestError:
    return BadRequestError("invalid_signature", "Webhook signature verification failed.")


def verify_signature(
    payload: bytes, header: str | None, secret: str, *, tolerance_seconds: int, now: float
) -> None:
    if not header:
        raise invalid_signature()
    timestamp: int | None = None
    signatures: list[str] = []
    for item in header.split(","):
        key, _, value = item.strip().partition("=")
        # ASCII digits of a plausible length: int() refuses other scripts' digits and over 4,300 digits.
        if key == "t" and value.isascii() and value.isdigit() and len(value) <= 12:
            timestamp = int(value)
        elif key == "v1" and value:
            signatures.append(value)
    if timestamp is None or not signatures:
        raise invalid_signature()
    expected = hmac.new(secret.encode(), f"{timestamp}.".encode() + payload, hashlib.sha256).hexdigest()
    if not any(hmac.compare_digest(expected.encode(), candidate.encode()) for candidate in signatures):
        raise invalid_signature()
    if abs(now - timestamp) > tolerance_seconds:
        raise BadRequestError("stale_signature", "Webhook timestamp is outside the tolerance window.")


def sign_payload(payload: bytes, secret: str, timestamp: int) -> str:
    """Build a ``Stripe-Signature`` header value (used by tests and local tooling)."""
    mac = hmac.new(secret.encode(), f"{timestamp}.".encode() + payload, hashlib.sha256).hexdigest()
    return f"t={timestamp},v1={mac}"


class StripeClient:
    """Form-encoded calls to Stripe's REST API with the secret key as bearer token."""

    def __init__(self, settings: Settings, http: httpx.Client) -> None:
        if settings.stripe_secret_key is None:
            raise RuntimeError("Stripe is not configured")
        self._http = http
        self._base = settings.stripe_api_base.rstrip("/")
        self._key = settings.stripe_secret_key.get_secret_value()
        self._timeout = settings.stripe_timeout_seconds

    def _post(self, path: str, data: dict[str, str], *, idempotency_key: str | None = None) -> dict[str, Any]:
        headers = {"Authorization": f"Bearer {self._key}"}
        if idempotency_key is not None:
            headers["Idempotency-Key"] = idempotency_key
        return self._request("POST", path, data=data, headers=headers)

    def _request(
        self,
        method: str,
        path: str,
        *,
        headers: dict[str, str],
        data: dict[str, str] | None = None,
        tolerate: frozenset[int] = frozenset(),
    ) -> dict[str, Any]:
        try:
            response = self._http.request(
                method, f"{self._base}{path}", data=data, headers=headers, timeout=self._timeout
            )
        except httpx.HTTPError as exc:
            logger.warning("stripe request failed", extra={"path": path, "error": type(exc).__name__})
            raise _provider_error() from exc
        if response.status_code in tolerate:
            return {}
        if response.status_code >= 400:
            logger.warning("stripe returned an error", extra={"path": path, "status": response.status_code})
            raise _provider_error()
        body = response.json()
        if not isinstance(body, dict):
            raise _provider_error()
        return body

    def create_checkout_session(
        self,
        *,
        org_id: uuid.UUID,
        price_id: str,
        customer_id: str | None,
        success_url: str,
        cancel_url: str,
    ) -> str:
        data = {
            "mode": "subscription",
            "line_items[0][price]": price_id,
            "line_items[0][quantity]": "1",
            "success_url": success_url,
            "cancel_url": cancel_url,
            "client_reference_id": str(org_id),
            "subscription_data[metadata][org_id]": str(org_id),
            "metadata[org_id]": str(org_id),
        }
        if customer_id:
            data["customer"] = customer_id
        return _url(self._post("/v1/checkout/sessions", data))

    def create_portal_session(self, *, customer_id: str, return_url: str) -> str:
        return _url(
            self._post("/v1/billing_portal/sessions", {"customer": customer_id, "return_url": return_url})
        )

    def cancel_subscription(self, subscription_id: str) -> None:
        """Cancel immediately; a subscription that no longer exists (404) counts as already canceled."""
        self._request(
            "DELETE",
            f"/v1/subscriptions/{quote(subscription_id, safe='')}",
            headers={"Authorization": f"Bearer {self._key}"},
            tolerate=frozenset({404}),
        )


def _provider_error() -> AppError:
    return AppError("billing_provider_error", "The billing provider could not be reached.", status_code=502)


def _url(body: dict[str, Any]) -> str:
    url = body.get("url")
    if not isinstance(url, str) or not url.startswith("https://"):
        raise _provider_error()
    return url
