"""CSRF defence for cookie-authenticated requests (ARCHITECTURE §7).

Two independent checks apply to unsafe methods:

1. ``Origin`` (or, failing that, ``Referer``) must equal ``APP_ORIGIN``.
2. ``X-CSRF-Token`` must carry the session's CSRF token. The token is an HMAC of the session token, so the
   server can re-derive it for ``/auth/me`` without storing it; the session row stores only its SHA-256, and
   rotating the session token rotates the CSRF token with it.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
from urllib.parse import urlsplit

from stockwright.app.security.tokens import digest_matches, sha256

CSRF_HEADER = "X-CSRF-Token"
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
_DERIVATION_LABEL = b"stockwright/csrf/v1"


def derive_csrf_token(session_token: str) -> str:
    mac = hmac.new(session_token.encode(), _DERIVATION_LABEL, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(mac).decode().rstrip("=")


def csrf_digest(session_token: str) -> bytes:
    return sha256(derive_csrf_token(session_token))


def csrf_token_valid(presented: str | None, stored_digest: bytes) -> bool:
    return presented is not None and digest_matches(presented, stored_digest)


def request_origin(origin: str | None, referer: str | None) -> str | None:
    """The origin a browser declared for the request, normalised to ``scheme://host[:port]``."""
    source = origin if origin and origin != "null" else referer
    if not source:
        return None
    parts = urlsplit(source)
    if not parts.scheme or not parts.netloc:
        return None
    return f"{parts.scheme}://{parts.netloc}".lower()


def origin_allowed(origin: str | None, referer: str | None, app_origin: str) -> bool:
    declared = request_origin(origin, referer)
    # Compared as bytes: hmac.compare_digest refuses str holding non-ASCII characters (a TypeError, so a
    # 500 for a forged header; docs/security/ISSUES.md SEC-02).
    return declared is not None and hmac.compare_digest(declared.encode(), app_origin.encode())
