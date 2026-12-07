"""Handler registry. Product code registers handlers at import time::

    from stockwright.app.worker.registry import JobContext, register

    def run_backtest(ctx: JobContext) -> dict[str, object]: ...

    register("backtest", run_backtest)

and lists its module in ``STOCKWRIGHT_WORKER_HANDLER_MODULES`` so the worker imports it at start-up, after the
platform's own handlers (which are always loaded). Handlers run in a child process that re-imports them by
reference, so they must be module-level functions.
"""

from __future__ import annotations

import importlib
import uuid
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

from stockwright.app.config import Settings
from stockwright.app.db import Database
from stockwright.app.services.jobs import job_kind


@dataclass(frozen=True, slots=True)
class JobContext:
    job_id: uuid.UUID
    org_id: uuid.UUID | None
    kind: str
    payload: dict[str, Any]
    attempt: int
    settings: Settings
    database: Database


JobHandler = Callable[[JobContext], Mapping[str, Any] | None]


class PermanentJobError(Exception):
    """Raise from a handler to fail the job without further retries."""


_HANDLERS: dict[str, JobHandler] = {}


def handler_ref(handler: JobHandler) -> str:
    return f"{handler.__module__}:{handler.__qualname__}"


def resolve_handler(ref: str) -> JobHandler:
    module_name, _, qualname = ref.partition(":")
    target: Any = importlib.import_module(module_name)
    for part in qualname.split("."):
        target = getattr(target, part)
    if not callable(target):
        raise TypeError(f"{ref} is not callable")
    handler: JobHandler = target
    return handler


def register(kind: str, handler: JobHandler) -> None:
    job_kind(kind)  # the kind must be declared (services.jobs.register_job_kind)
    if "<locals>" in handler.__qualname__ or "<lambda>" in handler.__qualname__:
        raise ValueError(
            "job handlers must be module-level functions (they are re-imported in a child process)"
        )
    existing = _HANDLERS.get(kind)
    if existing is not None and existing is not handler:
        raise ValueError(f"a handler is already registered for job kind {kind!r}")
    _HANDLERS[kind] = handler


def handler_for(kind: str) -> JobHandler:
    return _HANDLERS[kind]


def registered_kinds() -> list[str]:
    return sorted(_HANDLERS)


# Registers send_email, export_org, delete_org and cancel_orphaned_subscription. Loaded unconditionally: if
# configuring product modules could drop it, account e-mails would queue up forever (claims only pick kinds
# with a handler).
PLATFORM_HANDLER_MODULE = "stockwright.app.worker.handlers"


def load_handler_modules(modules: tuple[str, ...]) -> None:
    """Import the platform handlers, then each configured product module (each registers its handlers)."""
    for module in (PLATFORM_HANDLER_MODULE, *modules):
        importlib.import_module(module)
