"""Clock skew tolerance (docs/operations/RELIABILITY.md §2.12).

Which clock each time-dependent decision uses, and how much skew it tolerates:

* the job queue (claim, heartbeat, reaping, backoff) and the rate limiter use only the database server's
  clock, so a worker or API host whose clock is wrong cannot reap a live job early or keep a dead one alive;
* sessions use the API process clock both when they are issued and when they are checked;
* Stripe webhooks are accepted within ``STRIPE_WEBHOOK_TOLERANCE_SECONDS`` (300 s) of the signature time;
* TOTP accepts the previous and the next 30 s step (RFC 6238 §5.2).
"""

from __future__ import annotations

import hmac
import re
import uuid
from datetime import timedelta

import psycopg
import pytest
from sqlalchemy import TextClause

from stockwright.app.context import Platform
from stockwright.app.errors import BadRequestError
from stockwright.app.security import rate_limit, totp
from stockwright.app.services.jobs import enqueue
from stockwright.app.services.stripe import sign_payload, verify_signature
from stockwright.app.worker import queue

pytestmark = pytest.mark.db

_QUEUE_STATEMENTS = ("_CLAIM", "_HEARTBEAT", "_SUCCEED", "_FAIL", "_RELEASE", "_REAP")


@pytest.mark.parametrize("name", _QUEUE_STATEMENTS)
def test_queue_transitions_take_time_from_the_database_only(name: str) -> None:
    statement: TextClause = getattr(queue, name)
    parameters = set(statement._bindparams)
    assert not {p for p in parameters if re.search(r"now|time|at$|clock", p)}, parameters
    assert "now()" in str(statement)


def test_the_rate_limiter_uses_the_database_clock() -> None:
    for statement in (rate_limit._REFILL_SQL, rate_limit._PRUNE_SQL):
        assert "clock_timestamp()" in str(statement)
        assert not {p for p in statement._bindparams if re.search(r"now|time|clock", p)}


def test_reaping_ignores_the_workers_clock(platform: Platform, owner_conn: psycopg.Connection) -> None:
    """A job heartbeating 119 s ago (database time) is alive at a 120 s threshold, at 121 s it is reaped,
    whatever the clock of the process running the reaper says."""
    with platform.database.transaction() as db:
        alive = enqueue(db, "rebuild_demand", org_id=None, payload={}).id
        dead = enqueue(db, "rebuild_demand", org_id=None, payload={}).id
    for job_id, age in ((alive, 119), (dead, 121)):
        owner_conn.execute(
            "UPDATE jobs SET status = 'running', locked_by = 'skewed', heartbeat_at = now() - %s"
            " WHERE id = %s",
            (timedelta(seconds=age), job_id),
        )
    reaped = queue.reap(platform.database.engine, stale_seconds=120, backoff_seconds=0)
    assert dead in reaped
    assert alive not in reaped
    owner_conn.execute("UPDATE jobs SET status = 'cancelled' WHERE id = ANY(%s)", ([alive, dead],))


@pytest.mark.parametrize(("skew", "accepted"), [(-299, True), (299, True), (-301, False), (301, False)])
def test_webhook_signatures_tolerate_five_minutes_of_skew(skew: int, accepted: bool) -> None:
    payload = b'{"id": "evt_skew"}'
    signed_at = 1_800_000_000
    header = sign_payload(payload, "whsec_skew", signed_at)
    if accepted:
        verify_signature(payload, header, "whsec_skew", tolerance_seconds=300, now=signed_at + skew)
    else:
        with pytest.raises(BadRequestError, match="tolerance window"):
            verify_signature(payload, header, "whsec_skew", tolerance_seconds=300, now=signed_at + skew)


@pytest.mark.parametrize(("skew", "accepted"), [(-30, True), (30, True), (-60, False), (60, False)])
def test_totp_tolerates_one_step_of_skew(skew: int, accepted: bool) -> None:
    secret = uuid.uuid4().bytes + uuid.uuid4().bytes
    issued_at = 1_800_000_015  # the middle of a step
    code = totp.hotp(secret, totp.time_step(issued_at))
    step = totp.matching_step(secret, code, issued_at + skew, None)
    assert (step is not None) is accepted
    if step is not None:
        assert hmac.compare_digest(totp.hotp(secret, step), code)
