"""Probes of a running local stack (uvicorn in front of the app, real argon2 parameters): response timing for
account enumeration, headers as served, CORS, Origin handling and cookie attributes.

Skipped unless ``STOCKWRIGHT_SECURITY_LIVE_URL`` names the API (for example ``http://127.0.0.1:8100``).
Optional: ``STOCKWRIGHT_SECURITY_LIVE_ORIGIN`` (the stack's APP_ORIGIN; default the URL), and
``STOCKWRIGHT_SECURITY_LIVE_EMAIL`` / ``..._PASSWORD`` for a verified synthetic account. Run only against a
stack you started yourself with synthetic data (docs/security/SECURITY_TESTING.md, "Live stack").
"""

from __future__ import annotations

import os
import statistics
import time
import uuid

import httpx
import pytest

LIVE_URL = os.environ.get("STOCKWRIGHT_SECURITY_LIVE_URL")
ORIGIN = os.environ.get("STOCKWRIGHT_SECURITY_LIVE_ORIGIN", LIVE_URL or "")
EMAIL = os.environ.get("STOCKWRIGHT_SECURITY_LIVE_EMAIL")
PASSWORD = os.environ.get("STOCKWRIGHT_SECURITY_LIVE_PASSWORD")

pytestmark = [
    pytest.mark.live,
    pytest.mark.skipif(not LIVE_URL, reason="STOCKWRIGHT_SECURITY_LIVE_URL is not set"),
]
HEADERS = (
    "content-security-policy",
    "x-content-type-options",
    "x-frame-options",
    "referrer-policy",
    "permissions-policy",
    "cross-origin-opener-policy",
    "cross-origin-resource-policy",
    "cache-control",
)


@pytest.fixture
def client() -> httpx.Client:
    assert LIVE_URL is not None
    with httpx.Client(base_url=LIVE_URL, timeout=30) as live:
        yield live


def test_served_responses_carry_the_security_headers(client: httpx.Client) -> None:
    responses = [
        client.get("/api/v1/healthz"),
        client.get("/api/v1/auth/me"),
        client.get("/api/v1/no-such-route"),
        client.put("/api/v1/healthz", headers={"Origin": ORIGIN}),
        client.post("/api/v1/auth/login", json={}, headers={"Origin": "https://evil.example"}),
        client.post(
            "/api/v1/auth/login",
            content=b"x" * 1_048_577,
            headers={"Origin": ORIGIN, "Content-Type": "application/json"},
        ),
    ]
    assert [r.status_code for r in responses] == [200, 401, 404, 405, 403, 413]
    for response in responses:
        missing = [h for h in HEADERS if h not in response.headers]
        assert missing == [], (response.status_code, missing)
        assert "access-control-allow-origin" not in response.headers


def test_no_cors_and_no_docs(client: httpx.Client) -> None:
    preflight = client.options(
        "/api/v1/auth/me", headers={"Origin": "https://evil.example", "Access-Control-Request-Method": "POST"}
    )
    assert not any(h.startswith("access-control-") for h in preflight.headers)
    for path in ("/docs", "/redoc", "/api/v1/docs", "/api/v1/redoc"):
        assert client.get(path).status_code == 404
    assert client.get("/api/v1/metrics").status_code == 404


def test_non_ascii_origin_is_refused(client: httpx.Client) -> None:
    response = client.post(
        "/api/v1/auth/login",
        json={"email": "a@example.com", "password": "x" * 12},
        headers={"Origin": "http://évil.example".encode()},
    )
    assert response.status_code == 403


@pytest.mark.skipif(not (EMAIL and PASSWORD), reason="no live synthetic account configured")
def test_session_cookie_attributes(client: httpx.Client) -> None:
    response = client.post(
        "/api/v1/auth/login", json={"email": EMAIL, "password": PASSWORD}, headers={"Origin": ORIGIN}
    )
    assert response.status_code == 200
    cookie = response.headers["set-cookie"]
    for attribute in ("HttpOnly", "SameSite=lax", "Path=/"):
        assert attribute.lower() in cookie.lower(), (attribute, cookie)
    assert "domain" not in cookie.lower()
    if ORIGIN.startswith("https://"):
        assert cookie.startswith("__Host-sw_session=")
        assert "Secure" in cookie


@pytest.mark.skipif(not EMAIL, reason="no live synthetic account configured")
def test_login_timing_does_not_reveal_accounts(client: httpx.Client) -> None:
    """Median latency of a wrong password for an existing account versus an unknown address, interleaved.
    Eight pairs stay inside the per-account (10) and per-IP (30 per 10 minutes) buckets. The eight wrong
    passwords lock the configured account (lockout doubles from 60 s after the fifth failure, so 480 s after
    the eighth) and spend its login bucket: re-running the live tests within that time fails the cookie and
    timing tests unless another account is configured."""
    known, unknown = [], []
    for i in range(8):
        for address, sink in ((EMAIL, known), (f"nobody-{i}-{uuid.uuid4().hex[:6]}@example.com", unknown)):
            started = time.perf_counter()
            response = client.post(
                "/api/v1/auth/login",
                json={"email": address, "password": "Wrong-password-123"},
                headers={"Origin": ORIGIN},
            )
            sink.append(time.perf_counter() - started)
            assert response.status_code == 401
    spread = max(statistics.quantiles(known, n=4)[2] - statistics.quantiles(known, n=4)[0], 0.005)
    assert abs(statistics.median(known) - statistics.median(unknown)) <= 2 * spread, (known, unknown)
