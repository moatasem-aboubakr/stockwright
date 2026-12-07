"""Postgres token-bucket rate limiting (ARCHITECTURE §7).

Each bucket is one ``rate_limits`` row. A hit runs in its own short transaction so the consumed token persists
even when the request that spent it fails (a failed login must still count). The row lock taken by the upsert
serialises concurrent hits on the same bucket across API processes.
"""

from __future__ import annotations

import hashlib
from dataclasses import dataclass

from sqlalchemy import Engine, text

from stockwright.app.config import RateLimitRule
from stockwright.app.errors import RateLimitedError

_REFILL_SQL = text(
    """
    INSERT INTO rate_limits AS b (key, tokens, updated_at)
    VALUES (:key, :capacity, clock_timestamp())
    ON CONFLICT (key) DO UPDATE SET
        tokens = LEAST(
            :capacity,
            b.tokens + GREATEST(0, EXTRACT(EPOCH FROM clock_timestamp() - b.updated_at)) * :refill
        ),
        updated_at = clock_timestamp()
    RETURNING tokens
    """
)
_SPEND_SQL = text("UPDATE rate_limits SET tokens = tokens - :cost WHERE key = :key")
_PRUNE_SQL = text(
    "DELETE FROM rate_limits WHERE updated_at < clock_timestamp() - make_interval(secs => :age)"
)


@dataclass(frozen=True, slots=True)
class RateLimitDecision:
    allowed: bool
    retry_after_seconds: float


def bucket_key(bucket: str, subject: str) -> str:
    """Subjects (IPs, e-mail addresses) are hashed so the table holds no personal data."""
    digest = hashlib.sha256(subject.strip().casefold().encode()).hexdigest()[:32]
    return f"{bucket}:{digest}"


class RateLimiter:
    def __init__(self, engine: Engine) -> None:
        self._engine = engine

    def hit(self, bucket: str, subject: str, rule: RateLimitRule, cost: float = 1.0) -> RateLimitDecision:
        key = bucket_key(bucket, subject)
        with self._engine.begin() as conn:
            available = float(
                conn.execute(
                    _REFILL_SQL, {"key": key, "capacity": rule.capacity, "refill": rule.refill_per_second}
                ).scalar_one()
            )
            if available >= cost:
                conn.execute(_SPEND_SQL, {"key": key, "cost": cost})
                return RateLimitDecision(allowed=True, retry_after_seconds=0.0)
        return RateLimitDecision(
            allowed=False, retry_after_seconds=(cost - available) / rule.refill_per_second
        )

    def enforce(self, bucket: str, subject: str, rule: RateLimitRule, cost: float = 1.0) -> None:
        decision = self.hit(bucket, subject, rule, cost)
        if not decision.allowed:
            raise RateLimitedError(decision.retry_after_seconds)

    def prune(self, older_than_seconds: float) -> int:
        """Delete buckets idle long enough to have refilled completely."""
        with self._engine.begin() as conn:
            return conn.execute(_PRUNE_SQL, {"age": older_than_seconds}).rowcount
