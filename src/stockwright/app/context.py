"""Process-wide collaborators shared by the API and the worker."""

from __future__ import annotations

from dataclasses import dataclass

from stockwright.app.config import Settings
from stockwright.app.db import Database
from stockwright.app.security.passwords import PasswordService
from stockwright.app.security.rate_limit import RateLimiter


@dataclass(frozen=True, slots=True)
class Platform:
    settings: Settings
    database: Database
    passwords: PasswordService
    limiter: RateLimiter

    @classmethod
    def build(cls, settings: Settings, database: Database | None = None) -> Platform:
        db = database or Database.from_settings(settings)
        return cls(
            settings=settings,
            database=db,
            passwords=PasswordService(
                time_cost=settings.password_hash_time_cost,
                memory_kib=settings.password_hash_memory_kib,
                parallelism=settings.password_hash_parallelism,
            ),
            limiter=RateLimiter(db.engine),
        )
