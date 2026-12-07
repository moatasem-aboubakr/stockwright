"""RUNBOOK statements about retention match what `services/retention.py` and the settings actually do.

RUNBOOK §11 step 3 is the text an operator copies into a reply to a deletion requester, so a stale claim there
(a missing retention job, audit entries without personal data) becomes a false statement to a data subject.
"""

from __future__ import annotations

import re

import pytest

from stockwright.app.config import Settings

from .support import REPO_ROOT

RUNBOOK = REPO_ROOT / "docs" / "operations" / "RUNBOOK.md"


def _section(heading: str) -> str:
    text = RUNBOOK.read_text(encoding="utf-8")
    match = re.search(rf"^#+ {re.escape(heading)}\n(.*?)(?=^#+ )", text, re.M | re.S)
    assert match, f"RUNBOOK has no section {heading!r}"
    return " ".join(match.group(1).split())


def _default_days(field: str) -> int:
    default = Settings.model_fields[field].default
    assert isinstance(default, int)
    return default


def _assert_names_period(section: str, field: str) -> None:
    variable = f"STOCKWRIGHT_{field.upper()}"
    expected = f"`{variable}`, default {_default_days(field)} days"
    assert expected in section, f"expected {expected!r} in the RUNBOOK section"


@pytest.fixture(scope="module")
def deletion_requests() -> str:
    return _section("11. Data deletion requests")


def test_deletion_reply_does_not_claim_a_missing_retention_job(deletion_requests: str) -> None:
    assert "no retention job" not in deletion_requests
    assert "DELETE FROM jobs" not in deletion_requests


@pytest.mark.parametrize(
    "field",
    [
        "retention_email_payload_days",
        "retention_job_days",
        "retention_export_days",
        "retention_audit_ip_days",
    ],
)
def test_deletion_reply_names_the_automatic_retention_periods(deletion_requests: str, field: str) -> None:
    _assert_names_period(deletion_requests, field)


def test_deletion_reply_says_audit_entries_hold_ip_and_free_text(deletion_requests: str) -> None:
    assert "not personal data" not in deletion_requests
    audit = re.search(r"\*\*Audit log\*\*(.*?)(?= - \*\*|$)", deletion_requests)
    assert audit, "RUNBOOK §11 step 3 has no audit-log item"
    assert "client IP" in audit.group(1)
    assert "free-text" in audit.group(1)


def test_disk_full_section_says_exports_expire_automatically() -> None:
    section = _section("9.14 Disk full")
    assert "can be deleted once downloaded" not in section
    _assert_names_period(section, "retention_export_days")
