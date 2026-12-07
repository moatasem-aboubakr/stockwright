"""GitHub Actions workflows, Dependabot, pre-commit and Makefile: structure and least privilege."""

from __future__ import annotations

import re
import shlex
import shutil
import subprocess
from pathlib import Path
from typing import Any

import pytest

from stockwright.cli import build_parser

from .support import REPO_ROOT

yaml = pytest.importorskip("yaml", reason="PyYAML is needed to parse the workflow files")

WORKFLOWS = REPO_ROOT / ".github" / "workflows"
CI = WORKFLOWS / "ci.yml"


def load(path: Path) -> dict[str, Any]:
    document = yaml.safe_load(path.read_text(encoding="utf-8"))
    assert isinstance(document, dict)
    return document


def workflow_files() -> list[Path]:
    return sorted(WORKFLOWS.glob("*.yml"))


@pytest.fixture(scope="module")
def ci() -> dict[str, Any]:
    return load(CI)


def test_ci_has_the_required_jobs(ci: dict[str, Any]) -> None:
    assert {
        "lint",
        "typecheck",
        "test",
        "python-security",
        "web",
        "secret-scan",
        "docker",
        "e2e",
    } <= set(ci["jobs"])


@pytest.mark.parametrize("path", workflow_files(), ids=lambda p: p.name)
def test_workflows_are_least_privilege_and_cancel_superseded_runs(path: Path) -> None:
    workflow = load(path)
    assert workflow["permissions"] == {"contents": "read"}
    assert workflow["concurrency"]["cancel-in-progress"] is True
    for name, job in workflow["jobs"].items():
        extra = {k: v for k, v in job.get("permissions", {}).items() if v == "write"}
        # Only CodeQL may upload results; nothing else ever writes.
        assert extra in ({}, {"security-events": "write"}), f"{path.name}:{name} {extra}"
        if extra:
            assert path.name == "codeql.yml"
        assert job.get("timeout-minutes"), f"{path.name}:{name} needs a timeout"


@pytest.mark.parametrize("path", workflow_files(), ids=lambda p: p.name)
def test_actions_are_pinned_to_a_release(path: Path) -> None:
    for ref in re.findall(r"uses:\s*([^\s#]+)", path.read_text()):
        repository, _, version = ref.partition("@")
        assert version, f"{ref}: unpinned action"
        assert re.fullmatch(r"v\d+(\.\d+){0,2}|[0-9a-f]{40}", version), (
            f"{ref}: pin a release tag or a commit SHA"
        )
        assert "/" in repository


# Contexts GitHub Actions makes available per key (docs: "Contexts reference", context availability).
# Using another one, e.g. `job.services.<id>.id` in a job's own `env`, makes the whole workflow file invalid,
# so no job runs at all.
_WORKFLOW_ENV_CONTEXTS = {"github", "secrets", "inputs", "vars"}
_JOB_LEVEL_CONTEXTS = {
    "env": {"github", "needs", "strategy", "matrix", "vars", "secrets", "inputs"},
    "runs-on": {"github", "needs", "strategy", "matrix", "vars", "inputs"},
    "timeout-minutes": {"github", "needs", "strategy", "matrix", "vars", "inputs"},
    "services": {"github", "needs", "strategy", "matrix", "vars", "secrets", "inputs"},
}


def _contexts(value: object) -> set[str]:
    found: set[str] = set()
    for expression in re.findall(r"\$\{\{(.*?)\}\}", str(value), re.S):
        found |= set(re.findall(r"(?<![\w.'\"-])([A-Za-z_][\w-]*)\s*[.\[]", expression))
    return found


@pytest.mark.parametrize("path", workflow_files(), ids=lambda p: p.name)
def test_expressions_use_only_contexts_available_where_they_appear(path: Path) -> None:
    workflow = load(path)
    unavailable = _contexts(workflow.get("env", {})) - _WORKFLOW_ENV_CONTEXTS
    assert not unavailable, f"{path.name}: workflow env uses {sorted(unavailable)}"
    for name, job in workflow["jobs"].items():
        for key, allowed in _JOB_LEVEL_CONTEXTS.items():
            unavailable = _contexts(job.get(key, "")) - allowed
            assert not unavailable, (
                f"{path.name}:{name}.{key} uses unavailable context(s) {sorted(unavailable)}"
            )


def test_context_scan_detects_the_job_context_in_job_env() -> None:
    assert _contexts({"X": "docker exec -i ${{ job.services.postgres.id }}"}) == {"job"}
    assert _contexts("${{ github.workflow }}-${{ matrix['language'] }}") == {"github", "matrix"}
    assert _contexts("${{ format('{0}.x', github.ref) }}") == {"github"}


def test_pull_requests_never_get_secrets_or_write_tokens(ci: dict[str, Any]) -> None:
    text = CI.read_text()
    assert "pull_request_target" not in text
    assert "secrets." not in text


def test_test_job_runs_against_postgres_17_with_coverage(ci: dict[str, Any]) -> None:
    job = ci["jobs"]["test"]
    assert job["services"]["postgres"]["image"].startswith("postgres:17")
    assert job["env"]["STOCKWRIGHT_TEST_DATABASE_URL"].endswith("/postgres")
    pytest_step = next(step for step in job["steps"] if "pytest" in str(step.get("run", "")))
    assert "job.services.postgres.id" in pytest_step["env"]["STOCKWRIGHT_TEST_PG_EXEC"]
    steps = " ".join(str(step.get("run", "")) for step in job["steps"])
    assert "libgomp1" in steps
    assert "--cov" in steps
    assert any(step.get("uses", "").startswith("actions/upload-artifact@") for step in job["steps"])


def test_docker_job_validates_compose_and_never_pushes(ci: dict[str, Any]) -> None:
    job = ci["jobs"]["docker"]
    text = " ".join(str(step.get("run", "")) for step in job["steps"])
    assert "docker compose -f deploy/docker-compose.yml --profile demo --profile ops config --quiet" in text
    for step in job["steps"]:
        if step.get("uses", "").startswith("docker/build-push-action@"):
            assert step["with"]["push"] is False


def test_e2e_job_skips_cleanly_without_specs(ci: dict[str, Any]) -> None:
    job = ci["jobs"]["e2e"]
    detect = job["steps"][1]
    assert detect["id"] == "detect"
    assert "web/e2e" in detect["run"]
    for step in job["steps"][2:]:
        assert "steps.detect.outputs.present == 'true'" in str(step.get("if", "")), step


def test_dependabot_covers_every_ecosystem() -> None:
    config = load(REPO_ROOT / ".github" / "dependabot.yml")
    ecosystems = {update["package-ecosystem"] for update in config["updates"]}
    assert ecosystems == {"uv", "npm", "github-actions", "docker", "docker-compose"}


def test_pre_commit_uses_the_locked_tools() -> None:
    config = load(REPO_ROOT / ".pre-commit-config.yaml")
    local = next(repo for repo in config["repos"] if repo["repo"] == "local")
    entries = {hook["id"]: hook["entry"] for hook in local["hooks"]}
    assert entries["ruff-check"].startswith("uv run --locked ruff")
    assert entries["mypy"].startswith("uv run --locked mypy")
    for repo in config["repos"]:
        if repo["repo"] != "local":
            assert re.fullmatch(r"v\d+\.\d+\.\d+", repo["rev"]), repo["repo"]


MAKE_TARGETS = (
    "setup",
    "lint",
    "typecheck",
    "test",
    "test-ml",
    "test-platform",
    "web",
    "up",
    "down",
    "migrate",
    "seed-demo",
    "backup",
    "restore",
    "openapi",
)


def test_makefile_declares_the_operator_targets() -> None:
    text = (REPO_ROOT / "Makefile").read_text()
    for target in MAKE_TARGETS:
        assert re.search(rf"^{re.escape(target)}:.*## ", text, re.M), f"missing documented target {target}"
    assert "DYLD_LIBRARY_PATH" in text


@pytest.mark.skipif(shutil.which("make") is None, reason="make is not installed")
@pytest.mark.parametrize("target", ["lint", "typecheck", "test-ml", "backup", "up"])
def test_makefile_targets_expand(target: str) -> None:
    result = subprocess.run(  # noqa: S603 - fixed arguments
        ["make", "-n", target, "DOCKER=docker"],  # noqa: S607 - make from PATH
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip()


@pytest.mark.skipif(shutil.which("make") is None, reason="make is not installed")
def test_restore_target_requires_a_backup_name() -> None:
    result = subprocess.run(
        ["make", "restore", "DOCKER=false"],  # noqa: S607 - make from PATH
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode != 0
    assert "usage: make restore BACKUP=" in result.stdout


# `docker compose run` options that take a value (the rest are flags).
_RUN_OPTIONS_WITH_VALUE = {
    "-e",
    "--env",
    "--entrypoint",
    "-u",
    "--user",
    "-w",
    "--workdir",
    "-v",
    "--volume",
    "--name",
}


def _compose_run_command(script: str, service: str) -> list[str]:
    """The container command a `docker compose ... run [options] SERVICE [ARGS]` line in ``script`` asks for.

    ARGS replace the service's `command`, and the image's entrypoint is `stockwright`, so ARGS must start with
    the CLI sub-command.
    """
    script = script.replace("\\\n", " ")
    line = next(line for line in script.splitlines() if " compose " in line and " run " in line)
    words = shlex.split(line.split("|")[-1])
    rest = words[words.index("run") + 1 :]
    index = 0
    while rest[index].startswith("-"):
        index += 2 if rest[index] in _RUN_OPTIONS_WITH_VALUE else 1
    assert rest[index] == service, rest
    return rest[index + 1 :]


def _assert_seeds_with_credentials(command: list[str]) -> None:
    """`stockwright seed-demo` exits 2 without an e-mail and a password; the jobs must supply both."""
    args = build_parser().parse_args(command)
    assert args.command == "seed-demo", command
    assert args.email, "seed-demo needs --email (the compose service sets neither e-mail nor password)"
    assert args.password_stdin, (
        "the password must be piped to --password-stdin, never put on the command line"
    )


def test_compose_run_command_parsing() -> None:
    assert _compose_run_command(
        "docker compose -f x.yml run --rm -T -e A=b api create-user --verified", "api"
    ) == [
        "create-user",
        "--verified",
    ]
    # Without a command after the service the service's own command runs: here that would lack credentials.
    with pytest.raises(SystemExit):
        build_parser().parse_args(_compose_run_command("docker compose run --rm seed-demo", "seed-demo"))


@pytest.mark.skipif(shutil.which("make") is None, reason="make is not installed")
def test_makefile_seed_demo_passes_the_demo_credentials() -> None:
    result = subprocess.run(
        ["make", "-n", "seed-demo", "DOCKER=docker", "DEMO_EMAIL=demo@example.com"],  # noqa: S607 - make from PATH
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    command = _compose_run_command(result.stdout, "seed-demo")
    _assert_seeds_with_credentials(command)
    assert command[command.index("--email") + 1] == "demo@example.com"


@pytest.mark.skipif(shutil.which("make") is None, reason="make is not installed")
def test_makefile_seed_demo_requires_an_email() -> None:
    result = subprocess.run(
        ["make", "seed-demo", "DOCKER=false"],  # noqa: S607 - make from PATH
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
        stdin=subprocess.DEVNULL,
    )
    assert result.returncode != 0
    assert "usage: make seed-demo DEMO_EMAIL=" in result.stdout


def test_e2e_job_seeds_the_demo_user_with_credentials(ci: dict[str, Any]) -> None:
    job = ci["jobs"]["e2e"]
    step = next(step for step in job["steps"] if step.get("name") == "Seed the demo tenant")
    _assert_seeds_with_credentials(_compose_run_command(step["run"], "seed-demo"))
    assert "$STOCKWRIGHT_E2E_EMAIL" in step["run"]
    assert job["env"]["STOCKWRIGHT_E2E_EMAIL"]
    # The generated password is masked in the log and handed to the Playwright steps through GITHUB_ENV.
    assert "::add-mask::" in step["run"]
    assert "STOCKWRIGHT_E2E_PASSWORD=" in step["run"]
