"""Random tokens and their at-rest digests.

Bearer secrets (session tokens, one-time links, API key secrets, recovery codes) are never stored: only their
SHA-256 digest is, so a database leak does not yield usable credentials. Tokens carry 256 bits of entropy,
which makes an unsalted fast hash appropriate (there is nothing to brute-force).
"""

from __future__ import annotations

import hashlib
import hmac
import secrets

TOKEN_BYTES = 32


def new_token() -> str:
    """A URL-safe token with 256 bits of entropy."""
    return secrets.token_urlsafe(TOKEN_BYTES)


def sha256(value: str | bytes) -> bytes:
    data = value.encode() if isinstance(value, str) else value
    return hashlib.sha256(data).digest()


def digest_matches(candidate: str | bytes, expected_digest: bytes) -> bool:
    """Constant-time comparison of ``sha256(candidate)`` with a stored digest."""
    return hmac.compare_digest(sha256(candidate), expected_digest)
