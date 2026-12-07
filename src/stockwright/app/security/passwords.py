"""Password policy and argon2id hashing (ARCHITECTURE §7)."""

from __future__ import annotations

import logging
import secrets
import unicodedata
from functools import lru_cache
from importlib import resources

from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError

from stockwright.app.errors import BadRequestError

MIN_LENGTH = 12
MAX_LENGTH = 128

logger = logging.getLogger(__name__)


@lru_cache(maxsize=1)
def common_passwords() -> frozenset[str]:
    text = resources.files("stockwright.app").joinpath("data/common_passwords.txt").read_text("utf-8")
    return frozenset(
        line.strip() for line in text.splitlines() if line.strip() and not line.lstrip().startswith("#")
    )


def normalise(password: str) -> str:
    """NFKC-normalise so visually identical inputs hash identically (NIST SP 800-63B §5.1.1.2)."""
    return unicodedata.normalize("NFKC", password)


def weak_password(reason: str, message: str) -> BadRequestError:
    return BadRequestError("weak_password", message, details={"reason": reason})


def check_policy(password: str, *, email: str) -> str:
    """Return the normalised password or raise ``weak_password``."""
    value = normalise(password)
    if len(value) < MIN_LENGTH:
        raise weak_password("too_short", f"Use at least {MIN_LENGTH} characters.")
    if len(value) > MAX_LENGTH:
        raise weak_password("too_long", f"Use at most {MAX_LENGTH} characters.")
    folded = value.casefold()
    if folded == email.strip().casefold():
        raise weak_password("equals_email", "Your password must not be your e-mail address.")
    if folded in common_passwords():
        raise weak_password("too_common", "This password is too common; choose a less predictable one.")
    return value


class PasswordService:
    """argon2id hashing with a precomputed dummy hash to equalise timing for unknown accounts."""

    def __init__(self, *, time_cost: int, memory_kib: int, parallelism: int) -> None:
        self._hasher = PasswordHasher(
            time_cost=time_cost, memory_cost=memory_kib, parallelism=parallelism, type=Type.ID
        )
        self._dummy_hash = self._hasher.hash(secrets.token_urlsafe(16))

    def hash(self, password: str) -> str:
        return self._hasher.hash(normalise(password))

    def verify(self, password_hash: str, password: str) -> bool:
        try:
            return self._hasher.verify(password_hash, normalise(password))
        except VerifyMismatchError:
            return False
        except (InvalidHashError, VerificationError):
            logger.error("stored password hash is malformed")
            return False

    def burn_time(self, password: str) -> None:
        """Spend the same work as a real verification (for accounts that do not exist)."""
        self.verify(self._dummy_hash, password)

    def needs_rehash(self, password_hash: str) -> bool:
        return self._hasher.check_needs_rehash(password_hash)
