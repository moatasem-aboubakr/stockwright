"""Start a throwaway Stockwright stack for the full-stack browser tests, run a command against it, tear
it down.

The stack is the real thing, on local ports only:

1. a new PostgreSQL database on the test server, bootstrapped exactly like production
   (``deploy/postgres/init.sql`` with the owner and runtime roles, then the migrations) by
   ``tests/db_support.py``;
2. the demo tenant from ``stockwright seed-demo`` (bundled sample, backtest, gate, forecast and a draft
   proposal, computed for real), whose owner gets a random password for this run only;
3. ``stockwright api`` (runtime role) and ``stockwright worker``;
4. the production SPA build served by ``vite preview`` (production CSP) with ``/api`` proxied to the API.

E-mail goes to a file outbox in the run's temporary directory, which the specs read for verification and
invitation links. Everything (processes, database, temporary directory) is removed on exit, also on Ctrl-C
or SIGTERM.

Usage::

    # run the full-stack Playwright specs (what `make e2e-fullstack` does)
    python scripts/e2e_stack.py -- npm --prefix web run e2e -- --project=fullstack

    # keep a stack up until Ctrl-C; the connection details are written to an env file (mode 0600)
    python scripts/e2e_stack.py

    # shrink screenshots in place (palette PNG, lossless when the image has at most 256 colours)
    python scripts/e2e_stack.py shrink-png docs/screenshots/*.png

The command after ``--`` receives PLAYWRIGHT_BASE_URL, STOCKWRIGHT_E2E_BASE_URL, STOCKWRIGHT_E2E_API_URL,
STOCKWRIGHT_E2E_EMAIL, STOCKWRIGHT_E2E_PASSWORD, STOCKWRIGHT_E2E_ORG_ID and STOCKWRIGHT_E2E_OUTBOX. Its exit
code is the script's exit code.
"""

from __future__ import annotations

import argparse
import base64
import contextlib
import json
import os
import secrets
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import urllib.error
import urllib.request
from collections.abc import Iterator, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import IO, Any

REPO = Path(__file__).resolve().parents[1]
WEB = REPO / "web"
sys.path.insert(0, str(REPO / "tests"))

DEFAULT_ADMIN_URL = "postgresql://postgres:devpostgres@127.0.0.1:54329/postgres"
DEMO_EMAIL = "demo.owner@example.com"
STOP_GRACE_SECONDS = 15.0
SIGTERM_EXIT_CODE = 128 + signal.SIGTERM


def _log(message: str) -> None:
    print(f"[e2e-stack] {message}", file=sys.stderr, flush=True)


class TerminatedError(Exception):
    """SIGTERM arrived: unwinds like Ctrl-C, so the command is stopped and the stack torn down at once."""


def _ignore_sigterm() -> None:
    """From here on the teardown runs to the end; a further SIGTERM must not interrupt it halfway."""
    if signal.getsignal(signal.SIGTERM) is _on_sigterm:
        signal.signal(signal.SIGTERM, signal.SIG_IGN)


def _on_sigterm(_signum: int, _frame: object) -> None:
    _ignore_sigterm()
    raise TerminatedError


def _omp_library_path() -> str | None:
    """LightGBM on macOS needs an OpenMP runtime: the libomp in torch or scikit-learn (as in the Makefile)."""
    if sys.platform != "darwin":
        return None
    site = (
        Path(sys.prefix)
        / "lib"
        / f"python{sys.version_info.major}.{sys.version_info.minor}"
        / "site-packages"
    )
    for candidate in (site / "torch" / "lib", site / "sklearn" / ".dylibs"):
        if candidate.is_dir():
            return str(candidate)
    return None


@dataclass
class Stack:
    api_port: int
    web_port: int
    workdir: Path
    database_name: str
    admin_url: str
    database_url: str = ""
    demo_password: str = field(default_factory=lambda: secrets.token_urlsafe(24))
    org_id: str = ""
    processes: list[tuple[str, subprocess.Popen[bytes], IO[bytes]]] = field(default_factory=list)

    @property
    def outbox(self) -> Path:
        return self.workdir / "outbox"

    @property
    def logs(self) -> Path:
        return self.workdir / "logs"

    @property
    def origin(self) -> str:
        return f"http://localhost:{self.web_port}"

    @property
    def api_url(self) -> str:
        return f"http://127.0.0.1:{self.api_port}"

    def app_env(self, families: str | None) -> dict[str, str]:
        """Settings shared by seed-demo, the API and the worker (the encryption key must be the same)."""
        env = {key: value for key, value in os.environ.items() if not key.startswith("STOCKWRIGHT_")}
        env.update(
            {
                "STOCKWRIGHT_ENVIRONMENT": "development",
                "STOCKWRIGHT_DATABASE_URL": self.database_url,
                "STOCKWRIGHT_APP_ORIGIN": self.origin,
                "STOCKWRIGHT_SECRET_ENCRYPTION_KEY": base64.b64encode(secrets.token_bytes(32)).decode(),
                "STOCKWRIGHT_EMAIL_BACKEND": "file",
                "STOCKWRIGHT_EMAIL_OUTBOX_DIR": str(self.outbox),
                "STOCKWRIGHT_ARTIFACT_DIR": str(self.workdir / "artifacts"),
                "STOCKWRIGHT_LOG_LEVEL": "INFO",
                "STOCKWRIGHT_WORKER_SHUTDOWN_GRACE_SECONDS": "5",
                # Every browser test signs in from 127.0.0.1; a re-run (CI retries) must not hit the per-IP
                # sign-in and sign-up buckets. Per-account limits and lockout keep their defaults.
                "STOCKWRIGHT_RATE_LIMIT_LOGIN_IP": json.dumps({"capacity": 200, "refill_per_second": 1}),
                "STOCKWRIGHT_RATE_LIMIT_REGISTER_IP": json.dumps({"capacity": 50, "refill_per_second": 0.1}),
                "HF_HUB_OFFLINE": "1",
                "PYTHONUNBUFFERED": "1",
            }
        )
        if families:
            env["STOCKWRIGHT_BACKTEST_FAMILIES"] = json.dumps(families.split(","))
        if (omp := _omp_library_path()) is not None:
            env["DYLD_LIBRARY_PATH"] = omp
        return env

    def test_env(self) -> dict[str, str]:
        env = dict(os.environ)
        env.update(
            {
                "PLAYWRIGHT_BASE_URL": self.origin,
                "STOCKWRIGHT_E2E_BASE_URL": self.origin,
                "STOCKWRIGHT_E2E_API_URL": self.api_url,
                "STOCKWRIGHT_E2E_EMAIL": DEMO_EMAIL,
                "STOCKWRIGHT_E2E_PASSWORD": self.demo_password,
                "STOCKWRIGHT_E2E_ORG_ID": self.org_id,
                "STOCKWRIGHT_E2E_OUTBOX": str(self.outbox),
            }
        )
        return env

    def spawn(self, name: str, command: Sequence[str], env: dict[str, str], cwd: Path = REPO) -> None:
        self.logs.mkdir(parents=True, exist_ok=True)
        log = (self.logs / f"{name}.log").open("ab")
        # A new session per process: teardown signals the whole group (uvicorn, worker children, esbuild).
        process = subprocess.Popen(  # noqa: S603 - fixed argument lists, no shell
            list(command), cwd=cwd, env=env, stdout=log, stderr=subprocess.STDOUT, start_new_session=True
        )
        self.processes.append((name, process, log))
        _log(f"started {name} (pid {process.pid})")

    def check_alive(self) -> None:
        for name, process, _ in self.processes:
            if process.poll() is not None:
                self.print_log(name)
                raise RuntimeError(f"{name} exited early with code {process.returncode}")

    def print_log(self, name: str, lines: int = 40) -> None:
        path = self.logs / f"{name}.log"
        if path.exists():
            tail = path.read_text(errors="replace").splitlines()[-lines:]
            _log(f"last lines of {name}.log:\n" + "\n".join(tail))

    def stop_processes(self) -> None:
        for name, process, log in reversed(self.processes):
            if process.poll() is None:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGTERM)
                try:
                    process.wait(timeout=STOP_GRACE_SECONDS)
                except subprocess.TimeoutExpired:
                    with contextlib.suppress(ProcessLookupError):
                        os.killpg(process.pid, signal.SIGKILL)
                    process.wait(timeout=5)
            # Children of a stopped leader (spawned job processes, esbuild) can outlive it; sweep the group.
            with contextlib.suppress(ProcessLookupError, PermissionError):
                os.killpg(process.pid, signal.SIGKILL)
            log.close()
            _log(f"stopped {name} (exit {process.returncode})")
        self.processes.clear()


def _wait_for(url: str, stack: Stack, timeout: float, what: str) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        stack.check_alive()
        try:
            with urllib.request.urlopen(url, timeout=2) as response:  # noqa: S310 - local http URL we built
                if response.status == 200:
                    return
        except (urllib.error.URLError, ConnectionError, TimeoutError):
            pass
        time.sleep(0.5)
    raise RuntimeError(f"{what} did not become ready at {url} within {timeout:.0f} s")


def _executable(name: str) -> str:
    venv_bin = Path(sys.executable).parent
    candidate = venv_bin / name
    if candidate.exists():
        return str(candidate)
    found = shutil.which(name)
    if found is None:
        raise RuntimeError(f"{name} not found (run from the project virtualenv)")
    return found


def _seed_demo(stack: Stack, env: dict[str, str], replay_weeks: int) -> None:
    _log("seeding the demo tenant (sample upload, backtest, gate, forecast, proposal)")
    started = time.monotonic()
    result = subprocess.run(  # noqa: S603 - fixed argument list, no shell
        [
            _executable("stockwright"),
            "seed-demo",
            "--email",
            DEMO_EMAIL,
            "--password-stdin",
            "--replay-weeks",
            str(replay_weeks),
        ],
        input=(stack.demo_password + "\n").encode(),
        cwd=REPO,
        env=env,
        capture_output=True,
        check=False,
    )
    (stack.logs / "seed-demo.log").write_bytes(result.stderr)
    if result.returncode != 0:
        stack.print_log("seed-demo")
        raise RuntimeError(f"seed-demo failed with code {result.returncode}")
    summary: dict[str, Any] = json.loads(result.stdout)
    stack.org_id = str(summary["org_id"])
    pipeline = summary.get("pipeline") or {}
    gate = pipeline.get("gate") or {}
    _log(
        f"seeded in {time.monotonic() - started:.0f} s: org {stack.org_id}, gate {gate.get('outcome')}, "
        f"proposal {pipeline.get('proposal_id')}"
    )


@contextlib.contextmanager
def running_stack(args: argparse.Namespace) -> Iterator[Stack]:
    from db_support import (  # type: ignore[import-not-found]  # noqa: PLC0415 - tests/ is on sys.path
        bootstrap_database,
        drop_database,
    )

    workdir = Path(tempfile.mkdtemp(prefix="stockwright-e2e-"))
    stack = Stack(
        api_port=args.api_port,
        web_port=args.web_port,
        workdir=workdir,
        database_name=f"sw_e2e_{secrets.token_hex(4)}",
        admin_url=args.admin_url,
    )
    stack.logs.mkdir(parents=True)
    created = False
    try:
        _log(f"creating database {stack.database_name} (migrations to head)")
        # Set before the call: CREATE DATABASE can succeed and init.sql or a migration fail (or a signal
        # arrive) inside bootstrap_database; the database must be dropped then too (the drop is IF EXISTS).
        created = True
        database = bootstrap_database(stack.admin_url, stack.database_name)
        stack.database_url = database.app_sqlalchemy_url
        env = stack.app_env(args.families)
        if args.seed:
            _seed_demo(stack, env, args.replay_weeks)
        stockwright = _executable("stockwright")
        stack.spawn("api", [stockwright, "api", "--host", "127.0.0.1", "--port", str(args.api_port)], env)
        stack.spawn("worker", [stockwright, "worker"], env)
        _wait_for(f"{stack.api_url}/api/v1/readyz", stack, 60, "the API")
        npm = shutil.which("npm")
        if npm is None:
            raise RuntimeError("npm not found")
        web_env = dict(os.environ, STOCKWRIGHT_API_URL=stack.api_url)
        if args.build:
            _log("building the SPA (npm run build)")
            subprocess.run([npm, "run", "build"], cwd=WEB, env=web_env, check=True, stdout=sys.stderr)  # noqa: S603
        stack.spawn(
            "web",
            [npm, "exec", "--", "vite", "preview", "--port", str(args.web_port), "--strictPort"],
            web_env,
            cwd=WEB,
        )
        _wait_for(f"{stack.origin}/sign-in", stack, 60, "the SPA")
        _wait_for(f"{stack.origin}/api/v1/readyz", stack, 30, "the SPA's API proxy")
        _log(f"stack ready: {stack.origin} (API {stack.api_url})")
        yield stack
    finally:
        _ignore_sigterm()
        stack.stop_processes()
        if created and not args.keep_db:
            drop_database(stack.admin_url, stack.database_name)
            _log(f"dropped database {stack.database_name}")
        if args.keep_workdir:
            _log(f"kept {workdir} (logs, outbox, artifacts)")
        else:
            shutil.rmtree(workdir, ignore_errors=True)


def _run_command(command: Sequence[str], env: dict[str, str]) -> int:
    """Runs the test command; on SIGTERM or Ctrl-C it is stopped first, then the stack is torn down."""
    process = subprocess.Popen(list(command), cwd=REPO, env=env)  # noqa: S603 - the caller's own command
    try:
        return process.wait()
    except BaseException:
        if process.poll() is None:
            process.terminate()
            try:
                process.wait(timeout=STOP_GRACE_SECONDS)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        raise


def _serve(args: argparse.Namespace) -> int:
    signal.signal(signal.SIGTERM, _on_sigterm)
    with running_stack(args) as stack:
        if args.command:
            command = list(args.command)
            if command and command[0] == "--":
                command = command[1:]
            _log(f"running: {' '.join(command)}")
            code = _run_command(command, stack.test_env())
            _log(f"command exited with {code}")
            return code
        env_file = stack.workdir / "e2e.env"
        descriptor = os.open(env_file, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "w") as handle:
            for key, value in stack.test_env().items():
                if key.startswith(("PLAYWRIGHT_", "STOCKWRIGHT_E2E_")):
                    handle.write(f"export {key}='{value}'\n")
        _log(f"connection details: source {env_file}; Ctrl-C or SIGTERM stops the stack")
        try:
            while True:
                stack.check_alive()
                time.sleep(1)
        except KeyboardInterrupt:
            pass
    return 0


def shrink_png(paths: Sequence[Path]) -> int:
    """Re-encode PNGs as palette images (adaptive 256 colours) when that is smaller; reports the sizes."""
    from PIL import Image  # noqa: PLC0415 - only this sub-command needs Pillow

    for path in paths:
        before = path.stat().st_size
        with Image.open(path) as image:
            rgb = image.convert("RGB")
        colours = rgb.getcolors(maxcolors=256)
        palette = rgb.quantize(colors=256, method=Image.Quantize.MEDIANCUT, dither=Image.Dither.NONE)
        tmp = path.with_suffix(".tmp.png")
        palette.save(tmp, optimize=True)
        if tmp.stat().st_size < before:
            tmp.replace(path)
        else:
            tmp.unlink()
        lossless = "lossless" if colours is not None else "quantised"
        print(f"{path}: {before / 1024:.0f} KB -> {path.stat().st_size / 1024:.0f} KB ({lossless})")
    return 0


def default_admin_url() -> str:
    """The test server's superuser URL: ``STOCKWRIGHT_TEST_DATABASE_URL`` as in ``tests/conftest.py`` and CI,
    then the older alias ``STOCKWRIGHT_TEST_ADMIN_URL``, then the local dev server on port 54329."""
    return (
        os.environ.get("STOCKWRIGHT_TEST_DATABASE_URL")
        or os.environ.get("STOCKWRIGHT_TEST_ADMIN_URL")
        or DEFAULT_ADMIN_URL
    )


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument(
        "--api-port", type=int, default=int(os.environ.get("STOCKWRIGHT_E2E_API_PORT", "8110"))
    )
    parser.add_argument(
        "--web-port", type=int, default=int(os.environ.get("STOCKWRIGHT_E2E_WEB_PORT", "5190"))
    )
    parser.add_argument(
        "--admin-url",
        default=default_admin_url(),
        help="test server superuser URL (default: $STOCKWRIGHT_TEST_DATABASE_URL, else 127.0.0.1:54329)",
    )
    parser.add_argument(
        "--families", default=None, help="comma-separated backtest families (default: the app's full set)"
    )
    parser.add_argument("--replay-weeks", type=int, default=12, help="demo weeks held back for weekly cycles")
    parser.add_argument("--no-seed", dest="seed", action="store_false", help="skip the demo tenant")
    parser.add_argument("--no-build", dest="build", action="store_false", help="serve the existing web/dist")
    parser.add_argument("--keep-db", action="store_true", help="do not drop the database at exit")
    parser.add_argument("--keep-workdir", action="store_true", help="keep logs, outbox and artifacts")
    parser.add_argument("command", nargs=argparse.REMAINDER, help="command to run against the stack")
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "shrink-png":
        return shrink_png([Path(item) for item in argv[1:]])
    args = build_parser().parse_args(argv)
    try:
        return _serve(args)
    except TerminatedError:
        _log("stopped by SIGTERM")
        return SIGTERM_EXIT_CODE
    except (RuntimeError, subprocess.CalledProcessError) as exc:
        _log(f"error: {exc}")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
