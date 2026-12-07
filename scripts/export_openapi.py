"""Write the API's OpenAPI document to a file (or stdout) without a database or network.

The web client generates its TypeScript types from this document (``npm run gen:api`` in ``web/``).
The app is built with throwaway test settings: nothing connects to PostgreSQL (the SQLAlchemy engine is
lazy), no secret from the environment is read, and the output is deterministic for a given code tree.

Usage::

    python scripts/export_openapi.py [OUTPUT]          # default: stdout
"""

from __future__ import annotations

import argparse
import base64
import json
import logging
import os
import sys
from collections.abc import Sequence
from pathlib import Path
from typing import Any

from pydantic import SecretStr

from stockwright.app.config import Settings
from stockwright.app.main import create_app


def build_openapi() -> dict[str, Any]:
    settings = Settings(
        environment="test",
        log_level="ERROR",
        log_json=False,
        expose_openapi=True,
        # Never used to connect; the engine is created lazily and the schema is built in memory.
        database_url=SecretStr("postgresql+psycopg://openapi-export@127.0.0.1:1/openapi_export"),
        # A random per-run key keeps the app from warning about an ephemeral key; nothing is encrypted.
        secret_encryption_key=SecretStr(base64.b64encode(os.urandom(32)).decode()),
        stripe_secret_key=None,
        stripe_webhook_secret=None,
    )
    app = create_app(settings)
    try:
        document: dict[str, Any] = app.openapi()
        return document
    finally:
        app.state.platform.database.dispose()


def render(document: dict[str, Any]) -> str:
    return json.dumps(document, indent=2, sort_keys=True, ensure_ascii=False) + "\n"


def main(argv: Sequence[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0] if __doc__ else None)
    parser.add_argument("output", nargs="?", type=Path, help="file to write (default: stdout)")
    args = parser.parse_args(argv)
    logging.disable(logging.WARNING)
    text = render(build_openapi())
    if args.output is None:
        sys.stdout.write(text)
    else:
        args.output.parent.mkdir(parents=True, exist_ok=True)
        args.output.write_text(text, encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
