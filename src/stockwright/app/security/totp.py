"""Time-based one-time passwords (RFC 6238 over RFC 4226 HOTP: HMAC-SHA1, 6 digits, 30 s) and recovery
codes."""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
from urllib.parse import quote, urlencode

STEP_SECONDS = 30
DIGITS = 6
# Accept the previous and next step to tolerate clock drift (RFC 6238 §5.2 recommends at most one).
DRIFT_STEPS = 1
SECRET_BYTES = 20  # RFC 4226 §4 recommends a 160-bit shared secret.
RECOVERY_CODE_COUNT = 10
_RECOVERY_ALPHABET = "abcdefghjkmnpqrstuvwxyz23456789"  # no 0/o, 1/l/i look-alikes


def generate_secret() -> bytes:
    return secrets.token_bytes(SECRET_BYTES)


def secret_base32(secret: bytes) -> str:
    return base64.b32encode(secret).decode().rstrip("=")


def provisioning_uri(secret: bytes, account: str, issuer: str = "Stockwright") -> str:
    """``otpauth://`` URI understood by authenticator apps (Key Uri Format)."""
    label = quote(f"{issuer}:{account}", safe="@:")
    query = urlencode(
        {
            "secret": secret_base32(secret),
            "issuer": issuer,
            "algorithm": "SHA1",
            "digits": DIGITS,
            "period": STEP_SECONDS,
        }
    )
    return f"otpauth://totp/{label}?{query}"


def hotp(secret: bytes, counter: int) -> str:
    digest = hmac.new(secret, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code = (struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF) % 10**DIGITS
    return str(code).zfill(DIGITS)


def time_step(unix_time: float) -> int:
    return int(unix_time // STEP_SECONDS)


def matching_step(secret: bytes, code: str, unix_time: float, last_used_step: int | None) -> int | None:
    """Return the time step ``code`` is valid for, or None.

    Steps at or before ``last_used_step`` are refused so a code cannot be replayed within its validity window.
    """
    candidate = code.strip().replace(" ", "")
    # isascii: str.isdigit also accepts other scripts' digits, which compare_digest cannot compare.
    if len(candidate) != DIGITS or not (candidate.isascii() and candidate.isdigit()):
        return None
    now = time_step(unix_time)
    matched: int | None = None
    for step in range(now - DRIFT_STEPS, now + DRIFT_STEPS + 1):
        # Evaluate every step (no early exit) so timing does not reveal which step matched.
        if hmac.compare_digest(hotp(secret, step), candidate) and (
            last_used_step is None or step > last_used_step
        ):
            matched = step
    return matched


def generate_recovery_codes(count: int = RECOVERY_CODE_COUNT) -> list[str]:
    """Codes like ``k7m2q-x9p4t`` (50 bits each), stored only as SHA-256 of the normalised form."""
    return [
        "-".join("".join(secrets.choice(_RECOVERY_ALPHABET) for _ in range(5)) for _ in range(2))
        for _ in range(count)
    ]


def normalise_recovery_code(code: str) -> str:
    return "".join(ch for ch in code.lower() if ch.isalnum())
