"""Helpers for platform tests: a browser-like client wrapper, outbox reading and job draining."""

from __future__ import annotations

import email
import email.policy
import re
import uuid
from dataclasses import dataclass, field
from email.message import EmailMessage
from pathlib import Path
from typing import Any

import httpx
from fastapi.testclient import TestClient

from stockwright.app.context import Platform
from stockwright.app.worker.executors import InlineExecutor
from stockwright.app.worker.runner import Worker

ORIGIN = "http://testserver"
PASSWORD = "correct horse battery staple"
CLIENT_IP = "203.0.113.10"


def unique_email(label: str = "user") -> str:
    return f"{label}-{uuid.uuid4().hex[:10]}@example.com"


@dataclass
class Browser:
    """A TestClient that behaves like the SPA: sends Origin and the CSRF header once it has a token."""

    client: TestClient
    csrf: str | None = None
    email: str | None = None
    user_id: uuid.UUID | None = None
    extra_headers: dict[str, str] = field(default_factory=dict)

    def _headers(self, headers: dict[str, str] | None) -> dict[str, str]:
        merged = {"Origin": ORIGIN, **self.extra_headers}
        if self.csrf:
            merged["X-CSRF-Token"] = self.csrf
        merged.update(headers or {})
        return merged

    def get(self, path: str, **kwargs: Any) -> httpx.Response:
        return self.client.get(path, headers=self._headers(kwargs.pop("headers", None)), **kwargs)

    def post(self, path: str, json: Any = None, **kwargs: Any) -> httpx.Response:
        return self.client.post(path, json=json, headers=self._headers(kwargs.pop("headers", None)), **kwargs)

    def patch(self, path: str, json: Any = None, **kwargs: Any) -> httpx.Response:
        return self.client.patch(
            path, json=json, headers=self._headers(kwargs.pop("headers", None)), **kwargs
        )

    def delete(self, path: str, json: Any = None, **kwargs: Any) -> httpx.Response:
        return self.client.request(
            "DELETE", path, json=json, headers=self._headers(kwargs.pop("headers", None)), **kwargs
        )

    def login(self, address: str, password: str = PASSWORD) -> httpx.Response:
        response = self.post("/api/v1/auth/login", {"email": address, "password": password})
        if response.status_code == 200:
            self.csrf = response.json()["csrf_token"]
            self.email = address
        return response


@dataclass
class Account:
    """A verified user signed in through the API."""

    user_id: uuid.UUID
    email: str
    browser: Browser


def run_jobs(platform: Platform) -> int:
    """Process every due job in-process (no child processes); returns how many ran."""
    worker = Worker(
        platform.settings,
        platform.database,
        InlineExecutor(platform.settings, platform.database),
        worker_id="test-drain",
    )
    processed = 0
    while worker.run_once():
        processed += 1
    return processed


def outbox_messages(outbox: Path, to: str) -> list[EmailMessage]:
    messages: list[EmailMessage] = []
    if not outbox.exists():
        return messages
    for path in sorted(outbox.glob("*.eml")):
        message = email.message_from_bytes(path.read_bytes(), policy=email.policy.default)
        assert isinstance(message, EmailMessage)
        if message["To"] == to:
            messages.append(message)
    return messages


def message_body(message: EmailMessage) -> str:
    part = message.get_body(preferencelist=("plain",))
    assert part is not None
    content = part.get_content()
    assert isinstance(content, str)
    return content


def token_from(message: EmailMessage, path: str) -> str:
    match = re.search(rf"{re.escape(ORIGIN + path)}#token=([A-Za-z0-9_\-]+)", message_body(message))
    assert match is not None, f"no {path} link in message"
    return match.group(1)


def error_code(response: httpx.Response) -> str:
    code = response.json()["error"]["code"]
    assert isinstance(code, str)
    return code
