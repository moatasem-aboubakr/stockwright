"""Postgres token buckets."""

from __future__ import annotations

import threading

import psycopg
import pytest

from stockwright.app.config import RateLimitRule
from stockwright.app.context import Platform
from stockwright.app.errors import RateLimitedError
from stockwright.app.security.rate_limit import bucket_key


def test_bucket_allows_capacity_then_reports_retry_after(platform: Platform) -> None:
    rule = RateLimitRule(capacity=3, refill_per_second=0.5)
    decisions = [platform.limiter.hit("test", "198.51.100.7", rule) for _ in range(4)]
    assert [d.allowed for d in decisions] == [True, True, True, False]
    assert 1.5 < decisions[-1].retry_after_seconds <= 2.0  # one token at 0.5/s, minus elapsed time
    with pytest.raises(RateLimitedError) as caught:
        platform.limiter.enforce("test", "198.51.100.7", rule)
    assert caught.value.headers["Retry-After"] in {"1", "2"}
    # Other subjects and buckets are independent.
    assert platform.limiter.hit("test", "198.51.100.8", rule).allowed
    assert platform.limiter.hit("other", "198.51.100.7", rule).allowed


def test_tokens_refill_over_time(platform: Platform, owner_conn: psycopg.Connection) -> None:
    rule = RateLimitRule(capacity=2, refill_per_second=1)
    for _ in range(2):
        platform.limiter.hit("refill", "subject", rule)
    assert not platform.limiter.hit("refill", "subject", rule).allowed
    owner_conn.execute(
        "UPDATE rate_limits SET updated_at = updated_at - interval '10 seconds' WHERE key = %s",
        (bucket_key("refill", "subject"),),
    )
    assert platform.limiter.hit("refill", "subject", rule).allowed
    tokens = owner_conn.execute(
        "SELECT tokens FROM rate_limits WHERE key = %s", (bucket_key("refill", "subject"),)
    ).fetchone()
    assert tokens is not None
    assert tokens[0] == pytest.approx(1.0, abs=0.1)  # refill capped at capacity


def test_concurrent_hits_never_overspend(platform: Platform) -> None:
    rule = RateLimitRule(capacity=5, refill_per_second=0.001)
    results: list[bool] = []
    lock = threading.Lock()

    def hit() -> None:
        decision = platform.limiter.hit("race", "subject", rule)
        with lock:
            results.append(decision.allowed)

    threads = [threading.Thread(target=hit) for _ in range(12)]
    for thread in threads:
        thread.start()
    for thread in threads:
        thread.join()
    assert results.count(True) == 5


def test_subjects_are_stored_hashed_and_case_folded(
    platform: Platform, owner_conn: psycopg.Connection
) -> None:
    rule = RateLimitRule(capacity=1, refill_per_second=0.001)
    platform.limiter.hit("login_account", "Ada@Example.com", rule)
    assert not platform.limiter.hit("login_account", "ada@example.com ", rule).allowed
    keys = [row[0] for row in owner_conn.execute("SELECT key FROM rate_limits")]
    assert keys == [bucket_key("login_account", "ada@example.com")]
    assert all("example" not in key for key in keys)


def test_prune_removes_idle_buckets(platform: Platform, owner_conn: psycopg.Connection) -> None:
    rule = RateLimitRule(capacity=1, refill_per_second=1)
    platform.limiter.hit("old", "a", rule)
    platform.limiter.hit("new", "b", rule)
    owner_conn.execute(
        "UPDATE rate_limits SET updated_at = now() - interval '2 days' WHERE key = %s",
        (bucket_key("old", "a"),),
    )
    assert platform.limiter.prune(86_400) == 1
    assert [r[0] for r in owner_conn.execute("SELECT key FROM rate_limits")] == [bucket_key("new", "b")]
