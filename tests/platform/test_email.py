"""E-mail backends and templates."""

from __future__ import annotations

import base64
import os
import smtplib
import time
from email.message import EmailMessage as MimeMessage
from pathlib import Path
from typing import Any, ClassVar

import pytest
from platform_support import message_body, outbox_messages
from pydantic import SecretStr

from stockwright.app import email
from stockwright.app.config import Settings
from stockwright.app.services import emails


def test_file_outbox_writes_complete_rfc5322_messages(tmp_path: Path) -> None:
    backend = email.FileOutboxBackend(tmp_path / "outbox", "Stockwright <no-reply@example.com>")
    backend.send(email.verify_email_message("ada@example.com", "http://app/verify-email#token=abc", 24))
    [message] = outbox_messages(tmp_path / "outbox", "ada@example.com")
    assert message["From"] == "Stockwright <no-reply@example.com>"
    assert message["Subject"] == "Confirm your Stockwright e-mail address"
    assert message["Message-ID"]
    assert message["Date"]
    assert "http://app/verify-email#token=abc" in message_body(message)
    assert not list((tmp_path / "outbox").glob("*.tmp"))


def test_file_outbox_is_refused_in_production() -> None:
    prod = Settings(
        environment="production",
        database_url="postgresql://stockwright_api:x@db/sw",
        app_origin="https://app.example.com",
        cookie_secure=True,
        email_backend="smtp",
        secret_encryption_key=base64.b64encode(os.urandom(32)).decode(),
    )
    with pytest.raises(RuntimeError, match="not allowed in production"):
        email.build_email_backend(prod.model_copy(update={"email_backend": "file"}))
    assert isinstance(email.build_email_backend(prod), email.SmtpBackend)


def test_links_carry_tokens_in_the_fragment() -> None:
    settings = Settings(app_origin="https://app.example.com")
    assert email.app_link(settings, "/reset-password", token="a+b/c") == (
        "https://app.example.com/reset-password#token=a%2Bb%2Fc"
    )
    assert email.app_link(settings, "settings/security") == "https://app.example.com/settings/security"


def test_user_controlled_text_cannot_inject_headers() -> None:
    message = email.invitation_message(
        "bob@example.com",
        org_name="Evil\r\nBcc: victim@example.com",
        inviter="Mallory\nX-Injected: 1",
        role="viewer",
        link="https://app/x",
        days=7,
    )
    mime = email.to_mime(message, "noreply@example.com")
    assert mime["Bcc"] is None
    assert mime["X-Injected"] is None
    assert mime["Subject"] == "You have been invited to Evil Bcc: victim@example.com on Stockwright"


class FakeSmtp:
    instances: ClassVar[list[FakeSmtp]] = []

    def __init__(self, host: str, port: int, timeout: float, **kwargs: Any) -> None:
        self.host, self.port, self.timeout = host, port, timeout
        self.calls: list[tuple[str, Any]] = []
        FakeSmtp.instances.append(self)

    def __enter__(self) -> FakeSmtp:
        return self

    def __exit__(self, *exc: object) -> None:
        self.calls.append(("quit", None))

    def starttls(self, context: Any) -> None:
        self.calls.append(("starttls", None))

    def login(self, user: str, password: str) -> None:
        self.calls.append(("login", (user, password)))

    def send_message(self, message: MimeMessage) -> None:
        self.calls.append(("send", message))


@pytest.mark.parametrize(
    ("security", "expected"),
    [("starttls", ["starttls", "login", "send", "quit"]), ("none", ["login", "send", "quit"])],
)
def test_smtp_backend_negotiates_tls_and_authenticates(
    monkeypatch: pytest.MonkeyPatch, security: str, expected: list[str]
) -> None:
    FakeSmtp.instances.clear()
    monkeypatch.setattr(smtplib, "SMTP", FakeSmtp)
    settings = Settings(
        email_backend="smtp",
        smtp_host="mail.example.com",
        smtp_port=2525,
        smtp_security=security,
        smtp_username="mailer",
        smtp_password=SecretStr("pw"),
        email_from="Stockwright <noreply@example.com>",
    )
    email.SmtpBackend(settings).send(
        email.security_notice_message("ada@example.com", "password changed", "https://x")
    )
    [smtp] = FakeSmtp.instances
    assert (smtp.host, smtp.port) == ("mail.example.com", 2525)
    assert [name for name, _ in smtp.calls] == expected
    assert ("login", ("mailer", "pw")) in smtp.calls
    sent = next(arg for name, arg in smtp.calls if name == "send")
    assert sent["To"] == "ada@example.com"
    assert "password changed" in sent["Subject"]


def test_implicit_tls_uses_smtp_ssl(monkeypatch: pytest.MonkeyPatch) -> None:
    FakeSmtp.instances.clear()
    monkeypatch.setattr(smtplib, "SMTP_SSL", FakeSmtp)
    settings = Settings(email_backend="smtp", smtp_security="tls", smtp_port=465)
    email.SmtpBackend(settings).send(email.security_notice_message("ada@example.com", "x", "https://x"))
    [smtp] = FakeSmtp.instances
    assert [name for name, _ in smtp.calls] == ["send", "quit"]  # no credentials configured, no STARTTLS


@pytest.mark.parametrize(
    ("text", "expected"),
    [
        ("SMTP refused <ann@example.com>: 550", "SMTP refused <[address]>: 550"),
        ("to a@b.com, c@d.org; e@f.io", "to [address], [address]; [address]"),
        ("a@b@c", "[address]@c"),
        ("no address here", "no address here"),
        ("@@x@@", "@@x@@"),
        ("tab\tu@v\tw", "tab\t[address]\tw"),
    ],
)
def test_redaction_replaces_every_address_and_nothing_else(text: str, expected: str) -> None:
    assert emails.redact_addresses(text) == expected


def test_redaction_is_linear_in_runs_without_an_address() -> None:
    """SEC-09: a long run with no "@" made the earlier pattern retry every position (quadratic: 14 s
    for 100,000 characters on the development machine); anchoring the match keeps it in milliseconds."""
    text = "x" * 100_000 + " ann@example.com"
    started = time.perf_counter()
    redacted = emails.redact_addresses(text)
    assert time.perf_counter() - started < 0.5
    assert redacted.endswith(" [address]")
