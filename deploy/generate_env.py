"""Create deploy/.env, deploy/.env.postgres and deploy/.env.migrate from the examples, with fresh secrets.

Usage::

    python deploy/generate_env.py [--origin https://stock.example.com] [--force]

Generated: the PostgreSQL superuser, owner-role and runtime-role passwords, the two database URLs built
from them, SECRET_ENCRYPTION_KEY (32 random bytes, base64) and METRICS_TOKEN. Everything else is copied from
the examples unchanged, so the result stays documented line by line. Each file holds only what its containers
need (least privilege):

* ``.env``: runtime settings for api, worker and seed-demo (runtime-role URL, encryption key, metrics token);
* ``.env.postgres``: superuser and role passwords, for postgres and the backup/restore jobs;
* ``.env.migrate``: the owner-role URL, the only file the migrate container receives.

Files are created with mode 0600 and an existing file is never overwritten without ``--force`` (overwriting
rotates every secret; read RUNBOOK "Secrets" first).

Standard library only, so it runs before any dependency is installed. Secrets are never printed.
"""

from __future__ import annotations

import argparse
import base64
import os
import re
import secrets
import sys
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urlsplit

DEPLOY_DIR = Path(__file__).resolve().parent
_ASSIGNMENT = re.compile(r"^(?P<comment>#\s*)?(?P<key>[A-Z][A-Z0-9_]*)=(?P<value>.*)$")


class TemplateError(ValueError):
    """The example file does not contain a line this generator must fill in."""


@dataclass(frozen=True)
class GeneratedSecrets:
    postgres_password: str
    owner_password: str
    api_password: str
    encryption_key: str
    metrics_token: str

    @classmethod
    def create(cls) -> GeneratedSecrets:
        return cls(
            postgres_password=secrets.token_urlsafe(32),
            owner_password=secrets.token_urlsafe(32),
            api_password=secrets.token_urlsafe(32),
            encryption_key=base64.b64encode(os.urandom(32)).decode("ascii"),
            metrics_token=secrets.token_urlsafe(32),
        )


def database_url(role: str, password: str, host: str, database: str) -> str:
    return f"postgresql+psycopg://{role}:{password}@{host}:5432/{database}"


def origin_settings(origin: str) -> dict[str, str]:
    """Settings implied by the public origin: https means a production deployment behind a TLS terminator."""
    parts = urlsplit(origin)
    # Same rules as Settings.app_origin: a value it would refuse must not be written into deploy/.env.
    if (
        parts.scheme not in {"http", "https"}
        or not parts.hostname
        or parts.path not in {"", "/"}
        or parts.query
        or parts.fragment
        or parts.username is not None
    ):
        raise ValueError(
            f"--origin must be a bare http(s) origin such as https://stock.example.com, got {origin!r}"
        )
    values = {"STOCKWRIGHT_APP_ORIGIN": f"{parts.scheme}://{parts.netloc}".lower()}
    if parts.scheme == "https":
        values |= {
            "STOCKWRIGHT_ENVIRONMENT": "production",
            "STOCKWRIGHT_COOKIE_SECURE": "true",
            "STOCKWRIGHT_TRUSTED_PROXY_COUNT": "2",
            "STOCKWRIGHT_EMAIL_BACKEND": "smtp",
        }
    return values


def fill_template(template: str, values: Mapping[str, str]) -> str:
    """Set every key in ``values`` on its (commented or active) line of ``template``; each must occur once."""
    seen: set[str] = set()
    lines: list[str] = []
    for line in template.splitlines():
        match = _ASSIGNMENT.match(line)
        if match is not None and match["key"] in values:
            key = match["key"]
            if key in seen:
                raise TemplateError(f"{key} is assigned more than once in the template")
            seen.add(key)
            lines.append(f"{key}={values[key]}")
        else:
            lines.append(line)
    missing = sorted(set(values) - seen)
    if missing:
        raise TemplateError(f"template has no line for {', '.join(missing)}")
    return "\n".join(lines) + "\n"


@dataclass(frozen=True)
class Rendered:
    env: str
    postgres: str
    migrate: str


def render(
    env_template: str,
    postgres_template: str,
    migrate_template: str,
    generated: GeneratedSecrets,
    *,
    origin: str | None = None,
    db_host: str = "postgres",
    db_name: str = "stockwright",
) -> Rendered:
    runtime = {
        "STOCKWRIGHT_DATABASE_URL": database_url("stockwright_api", generated.api_password, db_host, db_name),
        "STOCKWRIGHT_SECRET_ENCRYPTION_KEY": generated.encryption_key,
        "STOCKWRIGHT_METRICS_TOKEN": generated.metrics_token,
    }
    if origin is not None:
        runtime |= origin_settings(origin)
    privileged = {
        "POSTGRES_PASSWORD": generated.postgres_password,
        "STOCKWRIGHT_OWNER_PASSWORD": generated.owner_password,
        "STOCKWRIGHT_API_PASSWORD": generated.api_password,
    }
    migrate = {
        "STOCKWRIGHT_MIGRATION_DATABASE_URL": database_url(
            "stockwright_owner", generated.owner_password, db_host, db_name
        ),
    }
    return Rendered(
        env=fill_template(env_template, runtime),
        postgres=fill_template(postgres_template, privileged),
        migrate=fill_template(migrate_template, migrate),
    )


def write_private(path: Path, content: str, *, force: bool) -> None:
    """Write ``content`` readable by the owner only; refuse to replace an existing file unless forced."""
    flags = os.O_WRONLY | os.O_CREAT | (os.O_TRUNC if force else os.O_EXCL)
    descriptor = os.open(path, flags, 0o600)
    with os.fdopen(descriptor, "w", encoding="utf-8") as handle:
        handle.write(content)
    os.chmod(path, 0o600)


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=(__doc__ or "").splitlines()[0])
    parser.add_argument("--origin", help="public origin; https also switches to production settings")
    parser.add_argument("--force", action="store_true", help="overwrite existing files (rotates all secrets)")
    parser.add_argument("--db-host", default="postgres", help="database host in the URLs (default: postgres)")
    parser.add_argument("--db-name", default="stockwright", help="database name (default: stockwright)")
    parser.add_argument("--env-file", type=Path, default=DEPLOY_DIR / ".env")
    parser.add_argument("--postgres-env-file", type=Path, default=DEPLOY_DIR / ".env.postgres")
    parser.add_argument("--env-example", type=Path, default=DEPLOY_DIR / ".env.example")
    parser.add_argument("--postgres-env-example", type=Path, default=DEPLOY_DIR / ".env.postgres.example")
    parser.add_argument("--migrate-env-file", type=Path, default=DEPLOY_DIR / ".env.migrate")
    parser.add_argument("--migrate-env-example", type=Path, default=DEPLOY_DIR / ".env.migrate.example")
    args = parser.parse_args(argv)

    targets = (args.env_file, args.postgres_env_file, args.migrate_env_file)
    existing = [str(path) for path in targets if path.exists()]
    if existing and not args.force:
        print(
            f"refusing to overwrite {', '.join(existing)} (use --force to rotate every secret)",
            file=sys.stderr,
        )
        return 1
    try:
        rendered = render(
            args.env_example.read_text(encoding="utf-8"),
            args.postgres_env_example.read_text(encoding="utf-8"),
            args.migrate_env_example.read_text(encoding="utf-8"),
            GeneratedSecrets.create(),
            origin=args.origin,
            db_host=args.db_host,
            db_name=args.db_name,
        )
    except (OSError, ValueError) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    write_private(args.env_file, rendered.env, force=args.force)
    write_private(args.postgres_env_file, rendered.postgres, force=args.force)
    write_private(args.migrate_env_file, rendered.migrate, force=args.force)
    print(f"wrote {args.env_file}, {args.postgres_env_file} and {args.migrate_env_file} (mode 0600)")
    if args.origin is not None and args.origin.startswith("https://"):
        print(
            "production settings applied: set STOCKWRIGHT_SMTP_* and STOCKWRIGHT_EMAIL_FROM before starting"
        )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
