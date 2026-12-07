"""``stockwright`` administrative command line (API server, worker, migrations, user creation)."""

from __future__ import annotations

import argparse
import getpass
import sys
from collections.abc import Sequence

import uvicorn
from sqlalchemy import select

from stockwright.app.config import Settings
from stockwright.app.context import Platform
from stockwright.app.db import Database, utcnow
from stockwright.app.errors import AppError
from stockwright.app.logging import configure_logging
from stockwright.app.migrate import upgrade
from stockwright.app.models import User
from stockwright.app.security.passwords import check_policy
from stockwright.app.services import audit
from stockwright.app.services.audit import AuditAction
from stockwright.app.worker.executors import ProcessExecutor
from stockwright.app.worker.registry import load_handler_modules
from stockwright.app.worker.runner import Worker


def _api(args: argparse.Namespace) -> int:
    settings = Settings()
    uvicorn.run(
        "stockwright.app.main:create_app",
        factory=True,
        host=args.host,
        port=args.port,
        workers=args.workers,
        # The app derives the client address itself from TRUSTED_PROXY_COUNT; uvicorn must not rewrite it.
        proxy_headers=False,
        server_header=False,
        log_config=None,
        log_level=settings.log_level.lower(),
    )
    return 0


def _worker(args: argparse.Namespace) -> int:
    settings = Settings()
    configure_logging(settings.log_level, json_output=settings.log_json)
    load_handler_modules(settings.worker_handler_modules)
    database = Database.from_settings(settings, pool_size=2)
    try:
        Worker(settings, database, ProcessExecutor(settings)).run_forever()
    finally:
        database.dispose()
    return 0


def _migrate(args: argparse.Namespace) -> int:
    settings = Settings()
    if settings.migration_database_url is None:
        print("STOCKWRIGHT_MIGRATION_DATABASE_URL (owner role) is required", file=sys.stderr)
        return 2
    upgrade(settings.migration_database_url.get_secret_value(), args.revision, settings.migrations_dir)
    print(f"database upgraded to {args.revision}")
    return 0


def _read_password(from_stdin: bool) -> str:
    if from_stdin:
        return sys.stdin.readline().rstrip("\n")
    first = getpass.getpass("Password: ")
    if getpass.getpass("Repeat password: ") != first:
        raise SystemExit("passwords do not match")
    return first


def _create_user(args: argparse.Namespace) -> int:
    platform = Platform.build(Settings())
    try:
        try:
            normalised = check_policy(_read_password(args.password_stdin), email=args.email)
        except AppError as exc:
            print(f"rejected: {exc.message}", file=sys.stderr)
            return 2
        with platform.database.transaction() as db:
            if db.scalars(select(User.id).where(User.email == args.email)).first() is not None:
                print("a user with this e-mail already exists", file=sys.stderr)
                return 1
            now = utcnow()
            user = User(
                email=args.email,
                password_hash=platform.passwords.hash(normalised),
                display_name=args.display_name,
                email_verified_at=now if args.verified else None,
                is_platform_admin=args.platform_admin,
            )
            db.add(user)
            db.flush()
            audit.record(
                db,
                AuditAction.USER_REGISTERED,
                actor=audit.SYSTEM,
                target_type="user",
                target_id=user.id,
                details={"via": "cli", "platform_admin": args.platform_admin},
            )
            print(f"created user {user.id}")
        return 0
    finally:
        platform.database.dispose()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="stockwright", description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)

    api = commands.add_parser("api", help="run the HTTP API (uvicorn)")
    api.add_argument("--host", default="127.0.0.1")
    api.add_argument("--port", type=int, default=8000)
    api.add_argument("--workers", type=int, default=1)
    api.set_defaults(handler=_api)

    worker = commands.add_parser("worker", help="run the job worker")
    worker.set_defaults(handler=_worker)

    migrate = commands.add_parser("migrate", help="apply database migrations (owner role)")
    migrate.add_argument("--revision", default="head")
    migrate.set_defaults(handler=_migrate)

    create_user = commands.add_parser("create-user", help="create a user account")
    create_user.add_argument("--email", required=True)
    create_user.add_argument("--display-name", required=True)
    create_user.add_argument("--password-stdin", action="store_true", help="read the password from stdin")
    create_user.add_argument("--verified", action="store_true", help="mark the e-mail address as verified")
    create_user.add_argument("--platform-admin", action="store_true")
    create_user.set_defaults(handler=_create_user)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    code: int = args.handler(args)
    return code


if __name__ == "__main__":
    raise SystemExit(main())
