"""HTTP-layer controls: security headers on every response type, CORS, CSRF and Origin, the error envelope
and OpenAPI exposure (SECURITY_TESTING.md HDR-*, CORS-*, CSRF-*, ERR-*)."""

from __future__ import annotations

import uuid
from collections.abc import Callable

import httpx
import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from platform_support import CLIENT_IP, ORIGIN, Account, Browser, error_code, run_jobs
from pydantic import SecretStr

from stockwright.app.config import Environment, Settings
from stockwright.app.context import Platform
from stockwright.app.main import create_app

SECURITY_HEADERS = {
    "content-security-policy": (
        "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'"
    ),
    "x-content-type-options": "nosniff",
    "x-frame-options": "DENY",
    "referrer-policy": "no-referrer",
    "permissions-policy": "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
    "cross-origin-opener-policy": "same-origin",
    "cross-origin-resource-policy": "same-origin",
    "cache-control": "no-store",
}


def _assert_headers(response: httpx.Response, label: str) -> None:
    for name, value in SECURITY_HEADERS.items():
        assert response.headers.get(name) == value, (label, name, response.headers.get(name))
    assert "access-control-allow-origin" not in response.headers, label


def test_security_headers_on_every_response_type(
    platform: Platform,
    browser: Browser,
    make_account: Callable[..., Account],
    make_org: Callable[..., uuid.UUID],
) -> None:
    owner = make_account("headers")
    org_id = make_org(owner)
    export = owner.browser.post(f"/api/v1/orgs/{org_id}/export").json()["id"]
    run_jobs(platform)
    samples = {
        "200 json": browser.get("/api/v1/healthz"),
        "200 openapi": browser.get("/api/v1/openapi.json"),
        "200 zip": owner.browser.get(f"/api/v1/orgs/{org_id}/exports/{export}"),
        "401": browser.get("/api/v1/auth/me"),
        "403 origin": browser.client.post(
            "/api/v1/auth/login", json={}, headers={"Origin": "https://evil.example"}
        ),
        "403 csrf": owner.browser.client.patch(
            f"/api/v1/orgs/{org_id}", json={"name": "x"}, headers={"Origin": ORIGIN}
        ),
        "404 route": browser.get("/api/v1/no-such-route"),
        "404 org": owner.browser.get(f"/api/v1/orgs/{uuid.uuid4()}"),
        "405": browser.client.put("/api/v1/healthz", headers={"Origin": ORIGIN}),
        "413": browser.client.post(
            "/api/v1/auth/login",
            content=b"x" * (1_048_576 + 1),
            headers={"Origin": ORIGIN, "Content-Type": "application/json"},
        ),
        "422": browser.post("/api/v1/auth/login", {"email": "x"}),
    }
    assert samples["200 zip"].headers["content-type"] == "application/zip"
    for label, response in samples.items():
        assert label.split()[0] == str(response.status_code), (label, response.status_code)
        _assert_headers(response, label)


def test_headers_and_envelope_on_unhandled_errors(platform: Platform) -> None:
    app = create_app(platform=platform)

    @app.get("/api/v1/_boom")
    def boom() -> None:
        raise RuntimeError("secret detail /var/stockwright/artifacts")

    with TestClient(app, base_url=ORIGIN, raise_server_exceptions=False) as client:
        response = client.get("/api/v1/_boom")
    assert response.status_code == 500
    assert response.json() == {
        "error": {"code": "internal_error", "message": "An unexpected error occurred."}
    }
    assert "secret detail" not in response.text
    assert "Traceback" not in response.text
    _assert_headers(response, "500")


def test_cors_is_not_enabled_for_any_origin(browser: Browser, make_account: Callable[..., Account]) -> None:
    owner = make_account("cors")
    for origin in ("https://evil.example", ORIGIN, "null"):
        preflight = browser.client.options(
            "/api/v1/auth/me",
            headers={
                "Origin": origin,
                "Access-Control-Request-Method": "POST",
                "Access-Control-Request-Headers": "x-csrf-token",
            },
        )
        credentialed = owner.browser.client.get("/api/v1/auth/me", headers={"Origin": origin})
        for response in (preflight, credentialed):
            assert not any(h.startswith("access-control-") for h in response.headers), (
                origin,
                response.headers,
            )


@pytest.mark.parametrize(
    "headers",
    [
        {},
        {"Origin": "https://evil.example"},
        {"Origin": "null"},
        {"Origin": ORIGIN + ".evil.example"},
        {"Origin": "http://testserver@evil.example"},
        {"Origin": "https://testserver"},
        {"Referer": "https://evil.example/" + ORIGIN},
        {"Origin": "null", "Referer": "https://evil.example/page"},
    ],
    ids=[
        "none",
        "foreign",
        "null",
        "suffix",
        "userinfo",
        "scheme",
        "foreign-referer",
        "null-foreign-referer",
    ],
)
def test_unsafe_requests_need_the_app_origin(
    make_account: Callable[..., Account], headers: dict[str, str]
) -> None:
    owner = make_account("origin")
    client = owner.browser.client
    response = client.post(
        "/api/v1/orgs", json={"name": "x"}, headers={"X-CSRF-Token": owner.browser.csrf or "", **headers}
    )
    assert response.status_code == 403
    assert error_code(response) == "origin_rejected"


@pytest.mark.parametrize(
    "origin", [b"http://\xc3\xa9vil.example", b"http://testserver\xff", b"\xe2\x80\x8bhttp://testserver"]
)
def test_non_ascii_origin_is_rejected_not_a_server_error(browser: Browser, origin: bytes) -> None:
    """Regression SEC-02: a non-ASCII Origin reached hmac.compare_digest as str and raised TypeError (500)."""
    response = browser.client.post(
        "/api/v1/auth/login",
        json={"email": "a@example.com", "password": "x" * 12},
        headers={"Origin": origin},
    )
    assert response.status_code == 403
    assert error_code(response) == "origin_rejected"


@pytest.mark.parametrize(
    ("content_type", "payload"),
    [
        ("application/x-www-form-urlencoded", b"name=x"),
        (
            "multipart/form-data; boundary=b",
            b'--b\r\nContent-Disposition: form-data; name="name"\r\n\r\nx\r\n--b--\r\n',
        ),
        ("text/plain", b'{"name":"x"}'),
        ("application/json", b'{"name":"x"}'),
    ],
)
def test_cross_site_and_tokenless_writes_are_refused(
    make_account: Callable[..., Account], content_type: str, payload: bytes
) -> None:
    owner = make_account("csrf")
    client = owner.browser.client
    cross_site = client.post(
        "/api/v1/orgs",
        content=payload,
        headers={"Origin": "https://evil.example", "Content-Type": content_type},
    )
    tokenless = client.post(
        "/api/v1/orgs", content=payload, headers={"Origin": ORIGIN, "Content-Type": content_type}
    )
    wrong = client.post(
        "/api/v1/orgs",
        content=payload,
        headers={"Origin": ORIGIN, "Content-Type": content_type, "X-CSRF-Token": "A" * 43},
    )
    assert (cross_site.status_code, error_code(cross_site)) == (403, "origin_rejected")
    assert (tokenless.status_code, error_code(tokenless)) == (403, "csrf_failed")
    assert (wrong.status_code, error_code(wrong)) == (403, "csrf_failed")
    assert owner.browser.get("/api/v1/orgs").json() == []


def test_an_authorization_header_never_turns_a_cookie_into_a_credential(
    make_account: Callable[..., Account],
) -> None:
    """The Origin check is skipped for requests carrying Authorization (API keys); the cookie must then never
    authorise anything on its own: no CSRF token means refusal, and key endpoints ignore cookies."""
    owner = make_account("authz-header")
    client = owner.browser.client
    for header in ("Bearer junk", "Basic Zm9vOmJhcg==", "Bearer "):
        create = client.post("/api/v1/orgs", json={"name": "x"}, headers={"Authorization": header})
        assert create.status_code in (401, 403), (header, create.text)
        assert error_code(create) in {"csrf_failed", "session_required", "invalid_api_key"}
    signed = client.post(
        "/api/v1/orgs",
        json={"name": "x"},
        headers={"Authorization": "Bearer junk", "X-CSRF-Token": owner.browser.csrf or ""},
    )
    assert error_code(signed) == "session_required"
    assert owner.browser.get("/api/v1/orgs").json() == []


def test_validation_errors_do_not_echo_inputs(browser: Browser) -> None:
    response = browser.post("/api/v1/auth/login", {"email": "not-an-email", "password": "Hunter2-but-longer"})
    assert response.status_code == 422
    assert "Hunter2" not in response.text
    assert "not-an-email" not in response.text


def test_malformed_and_deeply_nested_json_is_a_client_error(browser: Browser) -> None:
    nested = b"[" * 100_000 + b"]" * 100_000
    for content in (nested, b"{", b"\xff\xfe", b'{"email": NaN}'):
        response = browser.client.post(
            "/api/v1/auth/login",
            content=content,
            headers={"Origin": ORIGIN, "Content-Type": "application/json"},
        )
        assert response.status_code in (400, 422), (content[:10], response.status_code)
        assert "Traceback" not in response.text


def test_production_hides_openapi_and_sends_hsts(platform: Platform, settings: Settings) -> None:
    production = settings.model_copy(
        update={
            "environment": Environment.PRODUCTION,
            "app_origin": "https://app.example.com",
            "cookie_secure": True,
            "email_backend": "smtp",
        }
    )
    app = create_app(platform=Platform.build(production, database=platform.database))
    with TestClient(app, base_url="https://app.example.com", client=(CLIENT_IP, 50000)) as client:
        for path in ("/api/v1/openapi.json", "/docs", "/redoc", "/api/v1/docs"):
            assert client.get(path).status_code == 404, path
        health = client.get("/api/v1/healthz")
    assert health.headers["strict-transport-security"] == "max-age=63072000; includeSubDomains"


def test_metrics_need_the_internal_token(platform: Platform, settings: Settings) -> None:
    configured = settings.model_copy(update={"metrics_token": SecretStr("internal-scrape-token")})
    app: FastAPI = create_app(platform=Platform.build(configured, database=platform.database))
    with TestClient(app, base_url=ORIGIN) as client:
        assert client.get("/api/v1/metrics").status_code == 404
        assert client.get("/api/v1/metrics", headers={"Authorization": "Bearer wrong"}).status_code == 404
        assert (
            client.get(
                "/api/v1/metrics", headers={"Authorization": "Bearer internal-scrape-tokén".encode()}
            ).status_code
            == 404
        )
        assert (
            client.get(
                "/api/v1/metrics", headers={"Authorization": "Bearer internal-scrape-token"}
            ).status_code
            == 200
        )
