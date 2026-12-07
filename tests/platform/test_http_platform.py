"""Cross-cutting HTTP behaviour: health and readiness, metrics, security headers, request ids, body limits,
error envelope and OpenAPI exposure."""

from __future__ import annotations

import base64
import os
import uuid
from collections.abc import Callable

import pytest
from fastapi import FastAPI
from fastapi.testclient import TestClient
from platform_support import CLIENT_IP, ORIGIN, Account, Browser, error_code
from pydantic import SecretStr

from stockwright.app.api import health
from stockwright.app.config import Settings
from stockwright.app.context import Platform
from stockwright.app.db import MIGRATION_HEAD
from stockwright.app.main import create_app
from stockwright.app.services import orgs

SECURITY_HEADERS = {
    "content-security-policy": (
        "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; object-src 'none'"
    ),
    "x-content-type-options": "nosniff",
    "x-frame-options": "DENY",
    "referrer-policy": "no-referrer",
    "cache-control": "no-store",
}


def _assert_security_headers(headers: dict[str, str] | object) -> None:
    for name, value in SECURITY_HEADERS.items():
        assert headers[name] == value, name  # type: ignore[index]
    assert "camera=()" in headers["permissions-policy"]  # type: ignore[index]


def test_liveness_and_readiness(browser: Browser) -> None:
    assert browser.get("/api/v1/healthz").json() == {"status": "ok"}
    assert browser.get("/api/v1/readyz").json() == {"status": "ready", "migration": MIGRATION_HEAD}


def test_readiness_fails_when_migrations_are_behind(
    browser: Browser, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(health, "MIGRATION_HEAD", "9999_future")
    response = browser.get("/api/v1/readyz")
    assert response.status_code == 503
    assert response.json()["error"]["details"] == {"expected": "9999_future", "current": MIGRATION_HEAD}


def test_readiness_reports_an_unreachable_database(platform: Platform, settings: Settings) -> None:
    broken = settings.model_copy(
        update={"database_url": SecretStr("postgresql+psycopg://nobody:x@127.0.0.1:1/none")}
    )
    app = create_app(platform=Platform.build(broken))
    with TestClient(app, base_url=ORIGIN) as client:
        response = client.get("/api/v1/readyz")
    assert response.status_code == 503
    assert error_code(response) == "database_unavailable"
    _assert_security_headers(response.headers)


def test_metrics_require_the_internal_token(browser: Browser) -> None:
    browser.get("/api/v1/healthz")
    assert browser.get("/api/v1/metrics").status_code == 404
    assert browser.get("/api/v1/metrics", headers={"Authorization": "Bearer wrong"}).status_code == 404
    response = browser.get("/api/v1/metrics", headers={"Authorization": "Bearer metrics-test-token"})
    assert response.status_code == 200
    assert (
        'stockwright_http_requests_total{method="GET",route="/api/v1/healthz",status="200"}' in response.text
    )
    assert "stockwright_http_request_duration_seconds_bucket" in response.text


def test_security_headers_on_success_and_error_responses(browser: Browser) -> None:
    for response in (
        browser.get("/api/v1/healthz"),
        browser.get("/api/v1/does-not-exist"),
        browser.get("/api/v1/auth/me"),
        browser.post("/api/v1/auth/login", {"email": "bad"}),
        browser.post("/api/v1/auth/login", {}, headers={"Origin": "https://evil.example"}),
    ):
        _assert_security_headers(response.headers)
        assert "strict-transport-security" not in response.headers  # development/test only over http


def test_hsts_and_openapi_in_production(platform: Platform, settings: Settings) -> None:
    prod = Settings(
        environment="production",
        database_url=settings.database_url,
        app_origin="https://app.stockwright.example",
        cookie_secure=True,
        email_backend="smtp",
        secret_encryption_key=base64.b64encode(os.urandom(32)).decode(),
        log_level="WARNING",
    )
    shared = Platform(
        settings=prod, database=platform.database, passwords=platform.passwords, limiter=platform.limiter
    )
    with TestClient(create_app(platform=shared), base_url="https://app.stockwright.example") as client:
        response = client.get("/api/v1/healthz")
        assert response.headers["strict-transport-security"] == "max-age=63072000; includeSubDomains"
        assert client.get("/api/v1/openapi.json").status_code == 404
    exposed = prod.model_copy(update={"expose_openapi": True})
    shared = Platform(
        settings=exposed, database=platform.database, passwords=platform.passwords, limiter=platform.limiter
    )
    with TestClient(create_app(platform=shared), base_url="https://app.stockwright.example") as client:
        assert client.get("/api/v1/openapi.json").json()["info"]["title"] == "Stockwright API"


def test_openapi_lists_platform_routes_in_development(browser: Browser) -> None:
    paths = browser.get("/api/v1/openapi.json").json()["paths"]
    for path in (
        "/api/v1/auth/login",
        "/api/v1/orgs/{org_id}/members/{user_id}",
        "/api/v1/billing/webhook",
        "/api/v1/orgs/{org_id}/jobs/{job_id}",
    ):
        assert path in paths
    assert "/api/v1/metrics" not in paths


def test_openapi_documents_the_error_envelope_on_every_operation(browser: Browser) -> None:
    document = browser.get("/api/v1/openapi.json").json()
    schemas = document["components"]["schemas"]
    # FastAPI's default {"detail": [...]} shape is never sent (install_error_handlers rewrites it).
    assert "HTTPValidationError" not in schemas
    envelope = {"$ref": "#/components/schemas/ErrorEnvelope"}
    operations = [
        (f"{method.upper()} {path}", operation)
        for path, by_method in document["paths"].items()
        for method, operation in by_method.items()
    ]
    assert operations
    for name, operation in operations:
        responses = operation["responses"]
        assert {"4XX", "5XX"} <= responses.keys(), name
        for status, response in responses.items():
            if status.startswith(("4", "5")):
                assert response["content"]["application/json"]["schema"] == envelope, (name, status)

    # A real validation error conforms to the documented schema.
    response = browser.post("/api/v1/auth/login", {"email": "not-an-address"})
    assert response.status_code == 422
    body = response.json()
    assert set(body) == set(schemas["ErrorEnvelope"]["required"]) == {"error"}
    error_schema = schemas["ErrorBody"]
    assert set(error_schema["required"]) <= set(body["error"]) <= set(error_schema["properties"])
    assert body["error"]["code"] == "validation_error"
    assert isinstance(body["error"]["details"]["errors"], list)


def test_request_ids_are_generated_or_propagated(browser: Browser) -> None:
    generated = browser.get("/api/v1/healthz").headers["x-request-id"]
    assert len(generated) == 32
    propagated = browser.get("/api/v1/healthz", headers={"X-Request-ID": "trace-abc-12345"})
    assert propagated.headers["x-request-id"] == "trace-abc-12345"
    sanitised = browser.get("/api/v1/healthz", headers={"X-Request-ID": "bad id\nwith newline"})
    assert sanitised.headers["x-request-id"] != "bad id\nwith newline"


def test_oversized_bodies_are_rejected(browser: Browser, settings: Settings) -> None:
    big = b"x" * (settings.max_request_body_bytes + 1)
    declared = browser.client.post(
        "/api/v1/auth/login", content=big, headers={"Origin": ORIGIN, "Content-Type": "application/json"}
    )
    assert declared.status_code == 413
    assert error_code(declared) == "payload_too_large"
    _assert_security_headers(declared.headers)

    def chunks() -> object:
        for _ in range(3):
            yield b"x" * (settings.max_request_body_bytes // 2)

    streamed = browser.client.post(
        "/api/v1/auth/login", content=chunks(), headers={"Origin": ORIGIN, "Content-Type": "application/json"}
    )
    assert streamed.status_code == 413


def test_upload_paths_get_the_larger_limit(app: FastAPI, settings: Settings) -> None:
    body = b"x" * (settings.max_request_body_bytes + 1)
    with TestClient(app, base_url=ORIGIN, client=(CLIENT_IP, 50000)) as client:
        response = client.post(
            f"/api/v1/orgs/{uuid.uuid4()}/uploads", content=body, headers={"Origin": ORIGIN}
        )
    # Not rejected by the body limit: the request reaches the (product) upload route, which requires sign-in.
    assert response.status_code == 401


def test_unexpected_errors_use_the_envelope_without_leaking_details(
    make_account: Callable[..., Account], monkeypatch: pytest.MonkeyPatch
) -> None:
    account = make_account()

    def explode(*args: object, **kwargs: object) -> object:
        raise RuntimeError("secret internal detail")

    monkeypatch.setattr(orgs, "list_user_orgs", explode)
    response = account.browser.get("/api/v1/orgs")
    assert response.status_code == 500
    assert response.json() == {
        "error": {"code": "internal_error", "message": "An unexpected error occurred."}
    }
    assert "secret internal detail" not in response.text
    _assert_security_headers(response.headers)
    assert response.headers["x-request-id"]


def test_method_not_allowed_uses_the_envelope(browser: Browser) -> None:
    response = browser.client.put("/api/v1/healthz", headers={"Origin": ORIGIN})
    assert response.status_code == 405
    assert error_code(response) == "method_not_allowed"
