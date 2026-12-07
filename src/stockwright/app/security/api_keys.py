"""API key format ``sw_<prefix>_<secret>``.

``prefix`` is 8 lowercase alphanumerics, unique, shown in the UI and used for lookup. ``secret`` is 32 random
bytes, URL-safe base64 without padding; only SHA-256 of the raw 32 bytes is stored.
"""

from __future__ import annotations

import base64
import binascii
import secrets
from dataclasses import dataclass

from stockwright.app.security.tokens import TOKEN_BYTES, sha256

PREFIX_LENGTH = 8
_PREFIX_ALPHABET = "abcdefghijklmnopqrstuvwxyz0123456789"
_SCHEME = "sw"


@dataclass(frozen=True, slots=True)
class GeneratedKey:
    plaintext: str
    prefix: str
    secret_hash: bytes


@dataclass(frozen=True, slots=True)
class ParsedKey:
    prefix: str
    secret: bytes


def generate_api_key() -> GeneratedKey:
    prefix = "".join(secrets.choice(_PREFIX_ALPHABET) for _ in range(PREFIX_LENGTH))
    secret = secrets.token_bytes(TOKEN_BYTES)
    encoded = base64.urlsafe_b64encode(secret).decode().rstrip("=")
    return GeneratedKey(plaintext=f"{_SCHEME}_{prefix}_{encoded}", prefix=prefix, secret_hash=sha256(secret))


def parse_api_key(raw: str) -> ParsedKey | None:
    # The secret alphabet contains "_", so split at most twice.
    parts = raw.strip().split("_", 2)
    if len(parts) != 3 or parts[0] != _SCHEME:
        return None
    prefix, encoded = parts[1], parts[2]
    if len(prefix) != PREFIX_LENGTH or any(ch not in _PREFIX_ALPHABET for ch in prefix):
        return None
    try:
        secret = base64.b64decode(encoded + "=" * (-len(encoded) % 4), altchars=b"-_", validate=True)
    except (binascii.Error, ValueError):
        return None
    if len(secret) != TOKEN_BYTES:
        return None
    return ParsedKey(prefix=prefix, secret=secret)
