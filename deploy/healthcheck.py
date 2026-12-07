"""Container health check for the Stockwright runtime image (stdlib + the installed package only).

Usage: ``python /app/deploy/healthcheck.py [api|worker|auto]`` (default ``auto``).

* ``api``: ``GET /api/v1/readyz`` on the local API process must answer 200 (database reachable and migrated to
  the expected head, ARCHITECTURE §10). Override the URL with ``STOCKWRIGHT_HEALTHCHECK_URL``.
* ``worker``: the worker has no HTTP port; it is healthy when its queue (the database behind
  ``STOCKWRIGHT_DATABASE_URL``) answers a round trip within the timeout.
* ``auto``: the mode is read from the container command line (``stockwright api`` / ``stockwright worker``).
  Any other command (``migrate``, ``create-user``) is a one-shot task and reports healthy.

Exit status 0 means healthy and 1 unhealthy, as Docker expects. Output is one line on stdout.
"""

from __future__ import annotations

import os
import sys
import urllib.error
import urllib.request
from collections.abc import Sequence
from pathlib import Path

DEFAULT_URL = "http://127.0.0.1:8000/api/v1/readyz"
TIMEOUT_SECONDS = 5.0
MODES = ("api", "worker")
_PROC_CMDLINE = Path("/proc/1/cmdline")
# The probe targets the API inside this container. HTTP(S)_PROXY variables set for egress (Stripe, SMTP
# relays) must not route it through a proxy, which would report the proxy's health instead of the API's.
_DIRECT = urllib.request.build_opener(urllib.request.ProxyHandler({}))


def detect_mode(argv: Sequence[str]) -> str | None:
    """The stockwright sub-command in a process argument vector, if it is one this check understands."""
    for index, arg in enumerate(argv):
        if Path(arg).name == "stockwright" and index + 1 < len(argv):
            command = argv[index + 1]
            return command if command in MODES else None
    return None


def api_url(argv: Sequence[str]) -> str:
    """The readiness URL: the explicit override, else the port the API was started with."""
    override = os.environ.get("STOCKWRIGHT_HEALTHCHECK_URL")
    if override:
        return override
    port: str | None = None
    for index, arg in enumerate(argv):
        if arg == "--port" and index + 1 < len(argv):
            port = argv[index + 1]
        elif arg.startswith("--port="):
            port = arg.split("=", 1)[1]
    if port is not None and port.isdigit() and 0 < int(port) < 65536:
        return f"http://127.0.0.1:{int(port)}/api/v1/readyz"
    return DEFAULT_URL


def check_api(url: str, timeout: float = TIMEOUT_SECONDS) -> tuple[bool, str]:
    if not url.startswith(("http://", "https://")):
        return False, f"refusing non-http health check URL {url!r}"
    # Scheme restricted to http(s) above, so urllib cannot be pointed at file:// or custom handlers.
    request = urllib.request.Request(url, headers={"User-Agent": "stockwright-healthcheck"})  # noqa: S310  # nosec B310
    try:
        with _DIRECT.open(request, timeout=timeout) as response:
            status = int(response.status)
    except urllib.error.HTTPError as exc:
        return False, f"api not ready: HTTP {exc.code}"
    except (urllib.error.URLError, OSError) as exc:
        return False, f"api unreachable: {exc}"
    if status != 200:
        return False, f"api not ready: HTTP {status}"
    return True, "api ready"


def check_worker(timeout: float = TIMEOUT_SECONDS) -> tuple[bool, str]:
    # Imported lazily so the api mode stays stdlib-only and fast.
    import psycopg  # noqa: PLC0415
    from sqlalchemy.exc import ArgumentError  # noqa: PLC0415

    from stockwright.app.config import Settings  # noqa: PLC0415

    try:
        url = Settings().sqlalchemy_url.set(drivername="postgresql").render_as_string(hide_password=False)
    except (ValueError, ArgumentError) as exc:
        return False, f"worker configuration invalid: {type(exc).__name__}"
    try:
        with psycopg.connect(url, connect_timeout=max(1, int(timeout))) as conn:
            conn.execute("SELECT 1").fetchone()
    except psycopg.Error as exc:
        # The message can contain the host but never the password; keep only the error class to be safe.
        return False, f"worker database unreachable: {type(exc).__name__}"
    return True, "worker database reachable"


def read_container_command(path: Path | None = None) -> list[str]:
    """Arguments of the container's main process (PID 1, or the command under docker-init)."""
    try:
        raw = (path or _PROC_CMDLINE).read_bytes()
    except OSError:
        return []
    return [part.decode(errors="replace") for part in raw.split(b"\0") if part]


def main(argv: Sequence[str] | None = None) -> int:
    args = list(sys.argv[1:] if argv is None else argv)
    requested = args[0] if args else "auto"
    if requested not in (*MODES, "auto"):
        print(f"usage: healthcheck.py [api|worker|auto] (got {requested!r})")
        return 2
    command = read_container_command()
    mode = detect_mode(command) if requested == "auto" else requested
    if mode == "api":
        healthy, message = check_api(api_url(command))
    elif mode == "worker":
        healthy, message = check_worker()
    else:
        healthy, message = True, "no long-running stockwright service in this container"
    print(message)
    return 0 if healthy else 1


if __name__ == "__main__":
    raise SystemExit(main())
