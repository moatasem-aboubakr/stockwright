"""Job kinds and handlers used by the worker tests. Importable by spawned child processes."""

from __future__ import annotations

import os
import time
import uuid
from typing import Any

from stockwright.app.services.jobs import JobKind, register_job_kind
from stockwright.app.worker.registry import JobContext, PermanentJobError, register

ECHO = "test_echo"
SLEEP = "test_sleep"
FLAKY = "test_flaky"
PERMANENT = "test_permanent"
HEAVY = "test_heavy"
LONG_SLEEP = "test_long_sleep"
CONTEXT_TYPES = "test_context_types"
TEST_KINDS = (ECHO, SLEEP, FLAKY, PERMANENT, HEAVY, LONG_SLEEP, CONTEXT_TYPES)


def echo(ctx: JobContext) -> dict[str, Any]:
    return {"payload": ctx.payload, "attempt": ctx.attempt, "pid": os.getpid()}


def sleep(ctx: JobContext) -> dict[str, Any]:
    time.sleep(float(ctx.payload["seconds"]))
    return {"slept": ctx.payload["seconds"]}


def context_types(ctx: JobContext) -> dict[str, Any]:
    return {
        "job_id": type(ctx.job_id).__name__,
        "org_id": type(ctx.org_id).__name__,
        "ids_are_uuids": isinstance(ctx.job_id, uuid.UUID) and isinstance(ctx.org_id, uuid.UUID),
    }


def flaky(ctx: JobContext) -> None:
    raise RuntimeError("boom")


def permanent(ctx: JobContext) -> None:
    raise PermanentJobError("cannot ever succeed")


register_job_kind(JobKind(ECHO, heavy=False, timeout_seconds=60, max_attempts=2))
register_job_kind(JobKind(SLEEP, heavy=False, timeout_seconds=1, max_attempts=3))
register_job_kind(JobKind(FLAKY, heavy=False, timeout_seconds=60, max_attempts=3))
register_job_kind(JobKind(PERMANENT, heavy=False, timeout_seconds=60, max_attempts=3))
register_job_kind(JobKind(HEAVY, heavy=True, timeout_seconds=60, max_attempts=1))
register_job_kind(JobKind(LONG_SLEEP, heavy=True, timeout_seconds=120, max_attempts=3))
register_job_kind(JobKind(CONTEXT_TYPES, heavy=False, timeout_seconds=60, max_attempts=1))
register(ECHO, echo)
register(SLEEP, sleep)
register(FLAKY, flaky)
register(PERMANENT, permanent)
register(HEAVY, echo)
register(LONG_SLEEP, sleep)
register(CONTEXT_TYPES, context_types)
