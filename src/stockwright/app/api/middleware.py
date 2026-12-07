"""Pure-ASGI middleware: request context (id, access log, metrics, last-resort error envelope), security
headers, request body limits and the Origin check for unsafe browser requests."""

from __future__ import annotations

import json
import logging
import re
import time
from collections.abc import Iterable

from starlette.datastructures import Headers, MutableHeaders
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from stockwright.app.config import Settings
from stockwright.app.logging import accept_or_generate_request_id, reset_request_id, set_request_id
from stockwright.app.metrics import HttpMetrics
from stockwright.app.security.csrf import SAFE_METHODS, origin_allowed

logger = logging.getLogger("stockwright.access")


async def send_error(
    send: Send, status: int, code: str, message: str, headers: Iterable[tuple[str, str]] = ()
) -> None:
    body = json.dumps({"error": {"code": code, "message": message}}).encode()
    raw_headers = [(b"content-type", b"application/json"), (b"content-length", str(len(body)).encode())]
    raw_headers.extend((k.lower().encode(), v.encode()) for k, v in headers)
    await send({"type": "http.response.start", "status": status, "headers": raw_headers})
    await send({"type": "http.response.body", "body": body})


def route_template(scope: Scope) -> str:
    """The matched route's path template including mount prefixes (bounded label cardinality for metrics).

    Routes included through routers keep their own (prefix-less) ``path``; the prefix is recovered as the
    part of the request path in front of the segment where the route's pattern matches.
    """
    route = scope.get("route")
    pattern = getattr(route, "path_regex", None)
    template = getattr(route, "path", None)
    if pattern is None or not isinstance(template, str):
        return "unmatched"
    path: str = scope["path"]
    for index, char in enumerate(path):
        if char == "/" and pattern.match(path[index:]):
            return path[:index] + template
    return template


class RequestContextMiddleware:
    def __init__(self, app: ASGIApp, metrics: HttpMetrics) -> None:
        self.app = app
        self.metrics = metrics

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        request_id = accept_or_generate_request_id(Headers(scope=scope).get("x-request-id"))
        token = set_request_id(request_id)
        started = time.perf_counter()
        status = 500
        response_started = False

        async def send_wrapper(message: Message) -> None:
            nonlocal status, response_started
            if message["type"] == "http.response.start":
                status = message["status"]
                response_started = True
                MutableHeaders(scope=message)["X-Request-ID"] = request_id
            await send(message)

        try:
            await self.app(scope, receive, send_wrapper)
        except Exception:
            logger.exception("unhandled error")
            if not response_started:
                await send_error(
                    send_wrapper,
                    500,
                    "internal_error",
                    "An unexpected error occurred.",
                )
        finally:
            elapsed = time.perf_counter() - started
            template = route_template(scope)
            method = scope["method"]
            self.metrics.observe(method, template, status, elapsed)
            logger.info(
                "request",
                extra={
                    "method": method,
                    "route": template,
                    "status": status,
                    "duration_ms": round(elapsed * 1000, 1),
                },
            )
            reset_request_id(token)


class SecurityHeadersMiddleware:
    """Headers of ARCHITECTURE §7. The API serves JSON only, so the CSP is maximally restrictive."""

    def __init__(self, app: ASGIApp, settings: Settings) -> None:
        self.app = app
        self.headers: dict[str, str] = {
            "Content-Security-Policy": (
                "default-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'self'; "
                "object-src 'none'"
            ),
            "X-Content-Type-Options": "nosniff",
            "X-Frame-Options": "DENY",
            "Referrer-Policy": "no-referrer",
            "Permissions-Policy": "camera=(), microphone=(), geolocation=(), payment=(), usb=()",
            "Cross-Origin-Opener-Policy": "same-origin",
            "Cross-Origin-Resource-Policy": "same-origin",
            "Cache-Control": "no-store",
        }
        if settings.is_production:
            self.headers["Strict-Transport-Security"] = "max-age=63072000; includeSubDomains"

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def send_wrapper(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = MutableHeaders(scope=message)
                for name, value in self.headers.items():
                    if name not in headers:
                        headers[name] = value
            await send(message)

        await self.app(scope, receive, send_wrapper)


class BodyTooLargeError(StarletteHTTPException):
    """Raised from ``receive`` once the streamed body passes the limit. It is an HTTPException so FastAPI's
    body parsing re-raises it unchanged (other exceptions there become a generic 400)."""

    def __init__(self, limit: int) -> None:
        super().__init__(413, f"The request body exceeds {limit} bytes.")
        self.limit = limit


class BodySizeLimitMiddleware:
    """Rejects bodies over the limit, by Content-Length up front and by counting streamed bytes otherwise."""

    def __init__(
        self, app: ASGIApp, *, default_limit: int, large_limit: int, large_paths: Iterable[str]
    ) -> None:
        self.app = app
        self.default_limit = default_limit
        self.large_limit = large_limit
        self.large_paths = [re.compile(p) for p in large_paths]

    def _limit(self, path: str) -> int:
        return self.large_limit if any(p.fullmatch(path) for p in self.large_paths) else self.default_limit

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        limit = self._limit(scope["path"])
        declared = Headers(scope=scope).get("content-length")
        # ASCII digits only (str.isdigit accepts other scripts), and never int() of thousands of digits.
        if (
            declared is not None
            and declared.isascii()
            and declared.isdigit()
            and (len(declared) > 18 or int(declared) > limit)
        ):
            await _too_large(send, limit)
            return
        received = 0
        response_started = False

        async def limited_receive() -> Message:
            nonlocal received
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    raise BodyTooLargeError(limit)
            return message

        async def send_wrapper(message: Message) -> None:
            nonlocal response_started
            response_started = response_started or message["type"] == "http.response.start"
            await send(message)

        try:
            await self.app(scope, limited_receive, send_wrapper)
        except BodyTooLargeError:
            if not response_started:
                await _too_large(send, limit)


async def _too_large(send: Send, limit: int) -> None:
    await send_error(send, 413, "payload_too_large", f"The request body exceeds {limit} bytes.")


class OriginCheckMiddleware:
    """Unsafe requests from browsers must declare ``Origin`` (or ``Referer``) equal to ``APP_ORIGIN``.

    Requests carrying an ``Authorization`` header (API keys) are not browser-ambient and are exempt, as are
    the listed machine-to-machine paths (the Stripe webhook, which is authenticated by its signature).
    """

    def __init__(self, app: ASGIApp, *, app_origin: str, exempt_paths: Iterable[str]) -> None:
        self.app = app
        self.app_origin = app_origin
        self.exempt_paths = frozenset(exempt_paths)

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] == "http"
            and scope["method"] not in SAFE_METHODS
            and scope["path"] not in self.exempt_paths
        ):
            headers = Headers(scope=scope)
            if "authorization" not in headers and not origin_allowed(
                headers.get("origin"), headers.get("referer"), self.app_origin
            ):
                await send_error(send, 403, "origin_rejected", "Cross-origin request rejected.")
                return
        await self.app(scope, receive, send)
