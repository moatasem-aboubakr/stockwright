"""PRD and THREAT_MODEL statements about what is implemented match the code.

The PRD's weekly-cycle workflow and model-registry requirement, and the THREAT_MODEL's status and test
columns, are read as statements of what exists today. These checks tie them to `services/cycles.py`, the
stages the application actually assigns, and the test suite, so a planned feature is not described as built
and a built one is not left marked as planned.
"""

from __future__ import annotations

import re

import pytest

from stockwright.app.models.enums import ModelStage

from .support import REPO_ROOT

PRD = REPO_ROOT / "docs" / "product" / "PRD.md"
THREAT_MODEL = REPO_ROOT / "docs" / "security" / "THREAT_MODEL.md"
APP = REPO_ROOT / "src" / "stockwright" / "app"
CYCLES = APP / "services" / "cycles.py"
TESTS = REPO_ROOT / "tests"

# `stage = ModelStage.X.value`, `stage=ModelStage.X.value` or `default=ModelStage.X.value`; never `==`, `!=`.
_STAGE_ASSIGNMENT = re.compile(r"(?:\bstage\s*|\bdefault)=\s*ModelStage\.(\w+)\.value")
_BACKTICKED = re.compile(r"`([^`]+)`")


def _assigned_stages() -> set[str]:
    names: set[str] = set()
    for path in APP.rglob("*.py"):
        names.update(_STAGE_ASSIGNMENT.findall(path.read_text(encoding="utf-8")))
    return {ModelStage[name].value for name in names}


def _cycle_source() -> str:
    return CYCLES.read_text(encoding="utf-8")


def _operate_item() -> str:
    text = PRD.read_text(encoding="utf-8")
    match = re.search(r"^6\. \*\*Operate\.\*\*(.*?)(?=^\S|\Z)", text, re.M | re.S)
    assert match, "PRD has no core workflow 6 (Operate)"
    return " ".join(match.group(1).split())


def _requirement(identifier: str) -> str:
    text = PRD.read_text(encoding="utf-8")
    match = re.search(rf"^\| {identifier} \|(.*)$", text, re.M)
    assert match, f"PRD has no {identifier} row"
    return match.group(1)


def _sentences(text: str) -> list[str]:
    return [s for s in re.split(r"(?<=\.)\s+", text) if s]


def test_assignment_scan_sees_the_stages_the_registry_sets() -> None:
    assert {"candidate", "champion", "archived", "rejected"} <= _assigned_stages()


def test_the_weekly_cycle_description_names_only_steps_the_cycle_runs() -> None:
    cycle = _cycle_source()
    runs_gate = "registry.promote(" in cycle or "registry.gate_preview(" in cycle
    shadow_assigned = ModelStage.SHADOW.value in _assigned_stages()
    for sentence in _sentences(_operate_item()):
        if "cycle runs" in sentence and not runs_gate:
            assert "gate" not in sentence, f"the cycle never runs the promotion gate: {sentence!r}"
        if "shadow" in sentence and not shadow_assigned:
            assert "planned" in sentence, f"no code puts a model in the shadow stage: {sentence!r}"
    if "registry.rollback_champion(" in cycle:
        assert "roll" in _operate_item(), "the cycle rolls back on a breach; workflow 6 should say so"


def test_the_registry_requirement_lists_only_stages_the_code_assigns() -> None:
    row = _requirement("FR-7")
    listed = re.search(r"(\w+(?:/\w+)+) stages", row)
    assert listed, "FR-7 should list the registry stages as a/b/c stages"
    assigned = _assigned_stages()
    assert set(listed.group(1).split("/")) <= assigned, f"FR-7 lists unassigned stages: {listed.group(1)}"
    for stage in {s.value for s in ModelStage} - assigned:
        if stage in row:
            assert "planned" in row, f"FR-7 names the unassigned stage {stage!r} without marking it planned"


def _threat_rows() -> list[list[str]]:
    rows = []
    for line in THREAT_MODEL.read_text(encoding="utf-8").splitlines():
        if re.match(r"^\| T\d+ \|", line):
            rows.append([cell.strip() for cell in line.strip().strip("|").split("|")])
    assert rows, "THREAT_MODEL has no T-rows"
    return rows


def _test_references(cell: str) -> list[tuple[str, str | None]]:
    """(file, function or None) per backticked test reference; `::name` and bare `test_x` reuse the file."""
    references: list[tuple[str, str | None]] = []
    current: str | None = None
    for token in _BACKTICKED.findall(cell):
        path, _, function = token.partition("::")
        if path.endswith(".py"):
            current = path
            references.append((path, function or None))
        elif current and (token.startswith("::") or re.fullmatch(r"test_\w+", token)):
            references.append((current, token.removeprefix("::")))
    return references


@pytest.mark.parametrize("row", _threat_rows(), ids=lambda row: row[0])
def test_threat_model_test_column_is_not_planned_and_its_references_exist(row: list[str]) -> None:
    test_cell = row[-1]
    assert "planned" not in test_cell, f"{row[0]}: the Test column says planned: {test_cell!r}"
    for path, function in _test_references(test_cell):
        file = TESTS / path
        assert file.is_file(), f"{row[0]}: {path} does not exist under tests/"
        if function:
            assert re.search(rf"^def {re.escape(function)}\(", file.read_text(encoding="utf-8"), re.M), (
                f"{row[0]}: {path} has no test {function}"
            )


def test_breach_rollback_is_not_marked_planned_once_the_cycle_does_it() -> None:
    assert "registry.rollback_champion(" in _cycle_source()
    text = THREAT_MODEL.read_text(encoding="utf-8")
    match = re.search(r"rollback on coverage breach \(([^)]*)\)", text)
    assert match, "THREAT_MODEL should state the status of rollback on coverage breach"
    assert "planned" not in match.group(1)
    for path, function in _test_references(match.group(1)):
        file = TESTS / path
        assert file.is_file()
        assert function
        assert f"def {function}(" in file.read_text(encoding="utf-8")
