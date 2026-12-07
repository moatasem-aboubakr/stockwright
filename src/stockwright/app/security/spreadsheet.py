"""CSV formula-injection defence (ARCHITECTURE §7, OWASP "CSV Injection").

Spreadsheet applications evaluate cells beginning with ``=``, ``+``, ``-``, ``@``, tab or carriage return as
formulas. Text cells starting with one of those are prefixed with a single quote; numbers are written as
numbers (a negative quantity is data, not a formula).
"""

from __future__ import annotations

import json
from datetime import date, datetime
from typing import Any

_FORMULA_TRIGGERS = ("=", "+", "-", "@", "\t", "\r")


def escape_text(value: str) -> str:
    return "'" + value if value.startswith(_FORMULA_TRIGGERS) else value


def csv_cell(value: Any) -> str | int | float:
    """Render a database value as a CSV cell; numbers stay numeric, everything textual is escaped."""
    if value is None:
        return ""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int | float):
        return value
    if isinstance(value, datetime | date):
        text = value.isoformat()
    elif isinstance(value, bytes):
        text = value.hex()
    elif isinstance(value, dict | list):
        text = json.dumps(value, default=str, separators=(",", ":"))
    else:
        text = str(value)
    return escape_text(text)
