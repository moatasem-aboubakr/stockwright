"""Outbound e-mail: SMTP for real delivery, a file outbox for development (refused in production)."""

from __future__ import annotations

import os
import smtplib
import ssl
import tempfile
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from email.message import EmailMessage as MimeMessage
from email.utils import format_datetime, make_msgid
from pathlib import Path
from typing import Protocol
from urllib.parse import urlencode

from stockwright.app.config import Settings


@dataclass(frozen=True, slots=True)
class EmailMessage:
    to: str
    subject: str
    body: str


class EmailBackend(Protocol):
    def send(self, message: EmailMessage) -> None: ...


def _header_safe(value: str) -> str:
    return " ".join("".join(ch if ch.isprintable() else " " for ch in value).split())


def to_mime(message: EmailMessage, sender: str) -> MimeMessage:
    mime = MimeMessage()
    mime["From"] = sender
    mime["To"] = message.to
    mime["Subject"] = _header_safe(message.subject)
    mime["Date"] = format_datetime(datetime.now(UTC))
    mime["Message-ID"] = make_msgid(domain="stockwright")
    mime["Auto-Submitted"] = "auto-generated"
    mime.set_content(message.body)
    return mime


class SmtpBackend:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings

    def send(self, message: EmailMessage) -> None:
        s = self._settings
        context = ssl.create_default_context()
        smtp: smtplib.SMTP
        if s.smtp_security == "tls":
            smtp = smtplib.SMTP_SSL(s.smtp_host, s.smtp_port, timeout=s.smtp_timeout_seconds, context=context)
        else:
            smtp = smtplib.SMTP(s.smtp_host, s.smtp_port, timeout=s.smtp_timeout_seconds)
        with smtp:
            if s.smtp_security == "starttls":
                smtp.starttls(context=context)
            if s.smtp_username and s.smtp_password:
                smtp.login(s.smtp_username, s.smtp_password.get_secret_value())
            smtp.send_message(to_mime(message, s.email_from))


class FileOutboxBackend:
    """Writes each message as an ``.eml`` file; for local development and tests only."""

    def __init__(self, directory: Path, sender: str) -> None:
        self._directory = directory
        self._sender = sender

    def send(self, message: EmailMessage) -> None:
        self._directory.mkdir(parents=True, exist_ok=True)
        data = to_mime(message, self._sender).as_bytes()
        name = f"{datetime.now(UTC):%Y%m%dT%H%M%S%f}-{uuid.uuid4().hex[:8]}.eml"
        # Write then rename so readers never observe a partial file.
        fd, tmp = tempfile.mkstemp(dir=self._directory, suffix=".tmp")
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
        Path(tmp).replace(self._directory / name)


def build_email_backend(settings: Settings) -> EmailBackend:
    if settings.email_backend == "file":
        if settings.is_production:
            raise RuntimeError("the file e-mail outbox is not allowed in production")
        return FileOutboxBackend(settings.email_outbox_dir, settings.email_from)
    return SmtpBackend(settings)


def app_link(settings: Settings, path: str, **fragment: str) -> str:
    """A link into the SPA. Secrets travel in the URL fragment, which browsers never send to servers or
    include in ``Referer`` headers."""
    link = f"{settings.app_origin}/{path.lstrip('/')}"
    return f"{link}#{urlencode(fragment)}" if fragment else link


# --- templates (plain text) -------------------------------------------------------------------------------


def verify_email_message(to: str, link: str, hours: float) -> EmailMessage:
    return EmailMessage(
        to=to,
        subject="Confirm your Stockwright e-mail address",
        body=(
            "Welcome to Stockwright.\n\n"
            f"Confirm your e-mail address by opening this link (valid for {hours:g} hours):\n\n{link}\n\n"
            "If you did not create an account, you can ignore this message.\n"
        ),
    )


def account_exists_message(to: str, sign_in_link: str, reset_link: str) -> EmailMessage:
    return EmailMessage(
        to=to,
        subject="Someone tried to create a Stockwright account with your e-mail",
        body=(
            "Somebody (hopefully you) tried to register a new Stockwright account with this e-mail address, "
            "but an account already exists.\n\n"
            f"Sign in: {sign_in_link}\n"
            f"Forgot your password? {reset_link}\n\n"
            "If this was not you, no action is needed; your account is unchanged.\n"
        ),
    )


def password_reset_message(to: str, link: str, minutes: float) -> EmailMessage:
    return EmailMessage(
        to=to,
        subject="Reset your Stockwright password",
        body=(
            f"Use this link to choose a new password (valid for {minutes:g} minutes):\n\n{link}\n\n"
            "Resetting your password signs you out everywhere. If you did not ask for this, ignore this "
            "message; your password is unchanged.\n"
        ),
    )


def invitation_message(
    to: str, *, org_name: str, inviter: str, role: str, link: str, days: float
) -> EmailMessage:
    org = _header_safe(org_name)
    return EmailMessage(
        to=to,
        subject=f"You have been invited to {org} on Stockwright",
        body=(
            f'{_header_safe(inviter)} invited you to join the organisation "{org}" on Stockwright '
            f"as {role}.\n\n"
            f"Accept the invitation (valid for {days:g} days):\n\n{link}\n\n"
            "You will need to sign in or create an account with this e-mail address.\n"
        ),
    )


def security_notice_message(to: str, event: str, settings_link: str) -> EmailMessage:
    return EmailMessage(
        to=to,
        subject=f"Stockwright security notice: {event}",
        body=(
            f"This is a confirmation that the following happened on your account: {event}.\n\n"
            "If this was not you, reset your password immediately and review your active sessions:\n"
            f"{settings_link}\n"
        ),
    )
