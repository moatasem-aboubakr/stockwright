"""GitHub Actions workflows, Dependabot, pre-commit and Makefile: structure and least privilege."""

from __future__ import annotations

import ast
import importlib.util
import os
import re
import shlex
import shutil
import subprocess
import sys
import tomllib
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


# `uses: owner/repo[/path]@<full commit SHA> # vX.Y.Z`: a tag can be moved to other code after review, a
# commit SHA cannot; the comment records the release the SHA was resolved from (Dependabot updates both).
_PINNED_USES = re.compile(
    r"(?P<action>[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+(?:/[A-Za-z0-9_./-]+)?)@(?P<sha>[0-9a-f]{40})"
    r"[ \t]+#[ \t]+(?P<tag>v\d+\.\d+\.\d+)[ \t]*"
)
_USES_LINE = re.compile(r"^[ \t]*(?:-[ \t]+)?uses:[ \t]*(?P<value>.*)$", re.M)


def _uses_in_yaml(workflow: dict[str, Any]) -> list[str]:
    """Every ``uses`` value of a parsed workflow: reusable-workflow jobs and job steps."""
    found: list[str] = []
    for job in workflow["jobs"].values():
        if "uses" in job:
            found.append(job["uses"])
        found.extend(step["uses"] for step in job.get("steps", []) if "uses" in step)
    return found


def _pin_problems(text: str) -> list[str]:
    return [
        match["value"].strip()
        for match in _USES_LINE.finditer(text)
        if _PINNED_USES.fullmatch(match["value"].strip()) is None
    ]


@pytest.mark.parametrize("path", workflow_files(), ids=lambda p: p.name)
def test_actions_are_pinned_to_a_full_commit_sha(path: Path) -> None:
    text = path.read_text(encoding="utf-8")
    problems = _pin_problems(text)
    assert not problems, f"{path.name}: write `uses: owner/repo@<40-hex commit sha> # vX.Y.Z`: {problems}"
    # The line scan must see every `uses` the YAML parser sees (no flow-style mappings slipping past it).
    pinned = {match["value"].split("#")[0].strip() for match in _USES_LINE.finditer(text)}
    in_yaml = _uses_in_yaml(load(path))
    assert in_yaml, f"{path.name}: no actions found"
    assert set(in_yaml) <= pinned, sorted(set(in_yaml) - pinned)


def test_one_action_is_pinned_to_one_commit_everywhere() -> None:
    pins: dict[str, set[tuple[str, str]]] = {}
    for path in workflow_files():
        for match in _USES_LINE.finditer(path.read_text(encoding="utf-8")):
            parsed = _PINNED_USES.fullmatch(match["value"].strip())
            assert parsed is not None
            repository = "/".join(parsed["action"].split("/")[:2])
            pins.setdefault(repository, set()).add((parsed["sha"], parsed["tag"]))
    mixed = {repository: sorted(found) for repository, found in pins.items() if len(found) > 1}
    assert not mixed, f"the same action is pinned to different commits: {mixed}"


def test_pin_check_rejects_tags_short_shas_and_missing_comments() -> None:
    sha = "fbc6f3992d24b796d5a048ff273f7fcc4a7b6c09"
    good = (
        f"      - uses: actions/checkout@{sha} # v5.1.0\n"
        f"        uses: github/codeql-action/init@{sha} # v4.39.5"
    )
    assert _pin_problems(good) == []
    for bad in (
        "      - uses: actions/checkout@v5",
        "      - uses: actions/checkout@v5.1.0",
        f"      - uses: actions/checkout@{sha}",
        f"      - uses: actions/checkout@{sha[:12]} # v5.1.0",
        f"      - uses: actions/checkout@{sha} # v5",
        f"      - uses: actions/checkout@{sha.upper()} # v5.1.0",
        "      - uses: docker://alpine:3.20",
        "      - uses: ./.github/actions/local",
    ):
        assert _pin_problems(bad) == [bad.split("uses:")[1].strip()], bad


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


def _optional_extra_imports() -> set[str]:
    """Top-level modules that src imports inside a `try: ... except ImportError` guard (optional extras)."""
    modules: set[str] = set()
    for path in (REPO_ROOT / "src").rglob("*.py"):
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            if not isinstance(node, ast.Try):
                continue
            caught = {
                name.id
                for handler in node.handlers
                if handler.type is not None
                for name in ast.walk(handler.type)
                if isinstance(name, ast.Name)
            }
            if not caught & {"ImportError", "ModuleNotFoundError"}:
                continue
            for statement in node.body:
                for child in ast.walk(statement):
                    if isinstance(child, ast.Import):
                        modules |= {alias.name.split(".")[0] for alias in child.names}
                    elif isinstance(child, ast.ImportFrom) and child.module and child.level == 0:
                        modules.add(child.module.split(".")[0])
    return modules


def test_mypy_ignores_missing_optional_extra_modules() -> None:
    """CI's typecheck job and the pre-commit hook run `uv sync --locked` without extras, so a module that
    exists only in an optional extra (tsfm: torch, chronos, huggingface_hub) must be in the mypy
    ignore_missing_imports override, or `mypy --strict` fails with import-not-found in a fresh clone."""
    config = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    ignored = {
        pattern.removesuffix(".*")
        for override in config["tool"]["mypy"]["overrides"]
        if override.get("ignore_missing_imports")
        for pattern in ([override["module"]] if isinstance(override["module"], str) else override["module"])
    }
    optional = _optional_extra_imports()
    assert {"torch", "chronos", "huggingface_hub"} <= optional
    assert optional - ignored == set()


def _requirement_name(requirement: str) -> str:
    name = re.match(r"[A-Za-z0-9][A-Za-z0-9._-]*", requirement)
    assert name is not None, requirement
    return re.sub(r"[-_.]+", "-", name.group(0)).lower()


# Imports in experiments/ and benchmarks/ that only the tsfm extra provides (the default test run excludes
# the tsfm marker, and those code paths import them lazily behind an availability check).
_TSFM_ONLY_IMPORTS = frozenset({"torch", "huggingface_hub"})
# Import name -> distribution name where they differ.
_DISTRIBUTION_OF = {"yaml": "pyyaml"}


def test_default_sync_installs_what_the_test_suite_imports() -> None:
    """CI's test job and `make setup` run plain `uv sync --locked`, which installs the project dependencies
    and the `[tool.uv] default-groups` only. The default test run executes the experiment smoke pipeline
    (tests/experiments/conftest.py: matplotlib figures) and imports benchmarks/common.py
    (tests/ops/test_benchmarks.py: psutil), so every third-party module that experiments/ and benchmarks/
    import must be a direct requirement of that set, not something a developer venv happens to have."""
    config = tomllib.loads((REPO_ROOT / "pyproject.toml").read_text(encoding="utf-8"))
    groups = config["dependency-groups"]
    installed = {_requirement_name(r) for r in config["project"]["dependencies"]}
    for group in config["tool"]["uv"]["default-groups"]:
        installed |= {_requirement_name(r) for r in groups[group] if isinstance(r, str)}
    assert {_requirement_name(r) for r in config["project"]["optional-dependencies"]["tsfm"]} >= {"torch"}

    local = {path.stem for pattern in ("*.py", "tests/*.py") for path in REPO_ROOT.glob(pattern)}
    local |= {"stockwright", "experiments", "benchmarks", "tests"}
    imported: dict[str, set[str]] = {}
    for root in ("experiments", "benchmarks"):
        for path in (REPO_ROOT / root).rglob("*.py"):
            for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom) and node.module and node.level == 0:
                    names = [node.module]
                else:
                    continue
                for name in names:
                    top = name.split(".")[0]
                    if top in sys.stdlib_module_names or top in local or top in _TSFM_ONLY_IMPORTS:
                        continue
                    distribution = _requirement_name(_DISTRIBUTION_OF.get(top, top))
                    imported.setdefault(distribution, set()).add(str(path.relative_to(REPO_ROOT)))
    assert {"matplotlib", "psutil"} <= set(imported)
    missing = {name: sorted(paths) for name, paths in imported.items() if name not in installed}
    assert missing == {}, f"imported but not installed by `uv sync --locked`: {missing}"


def _bandit_arguments(command: str) -> list[str]:
    words = shlex.split(command)
    start = next(i for i, word in enumerate(words) if word.endswith("bandit"))
    return words[start + 1 :]


@pytest.mark.skipif(importlib.util.find_spec("bandit") is None, reason="bandit is not installed")
def test_bandit_gate_passes_on_the_repository(ci: dict[str, Any]) -> None:
    """The python-security job's bandit step (and `make security`, which scans a subset of its paths) must
    pass, or the job fails before pip-audit runs. A B608 finding needs a reviewed `# nosec B608`: bandit does
    not honour ruff's `# noqa: S608`."""
    step = next(s for s in ci["jobs"]["python-security"]["steps"] if "bandit" in s.get("run", ""))
    arguments = _bandit_arguments(step["run"])
    assert "-ll" in arguments
    recipe = re.search(r"^security:.*\n\t(.*bandit.*)$", (REPO_ROOT / "Makefile").read_text(), re.M)
    assert recipe, "the Makefile security target no longer runs bandit"
    paths = {w for w in arguments if not w.startswith("-")}
    assert {w for w in _bandit_arguments(recipe.group(1)) if not w.startswith("-")} <= paths
    result = subprocess.run(  # noqa: S603 - arguments come from the repository's own CI workflow
        [sys.executable, "-m", "bandit", *arguments],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr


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


def _runbook_section(heading: str) -> str:
    text = (REPO_ROOT / "docs" / "operations" / "RUNBOOK.md").read_text()
    match = re.search(rf"^#+ {re.escape(heading)}\n(.*?)(?=^#+ )", text, re.M | re.S)
    assert match, f"RUNBOOK has no section {heading!r}"
    return match.group(1)


@pytest.mark.skipif(shutil.which("make") is None, reason="make is not installed")
def test_runbook_restore_check_leaves_the_live_deployment_alone() -> None:
    """The monthly scratch restore must not need section 8's production steps (rename the database, move the
    artifacts aside): the restore job always extracts into the live artifact directory and refuses a non-empty
    one, so the documented `make restore` must pass --no-artifacts and the scratch database to restore.sh."""
    section = _runbook_section("Monthly restore check")
    assert not re.search(r"section 8, steps", section)
    assert "RENAME" not in section
    assert "mv /var/stockwright/artifacts" not in section
    commands = [line.strip() for line in section.splitlines() if line.strip().startswith("make restore ")]
    assert len(commands) == 1, commands
    words = shlex.split(commands[0].replace("${stamp}", "20261207T021500Z"))
    result = subprocess.run(  # noqa: S603 - arguments come from the repository's own RUNBOOK
        [*words, "DOCKER=echo"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    compose_call = result.stdout.strip().splitlines()[-1].split()
    assert compose_call[-3:] == ["restore", "/backups/20261207T021500Z", "--no-artifacts"], compose_call
    assert "RESTORE_DATABASE=stockwright_restore_check" in words  # make exports it to compose's PGDATABASE


@pytest.mark.skipif(shutil.which("make") is None, reason="make is not installed")
def test_make_ps_lists_the_exited_migrate_job() -> None:
    """RUNBOOK §2, §8 and §10 check that `migrate` shows `Exited (0)` with `make ps`. `docker compose ps`
    lists only running containers, so the one-shot migrate job is hidden unless the target passes -a/--all."""
    assert "make ps" in _runbook_section("2. First deployment")
    result = subprocess.run(
        ["make", "ps", "DOCKER=echo"],  # noqa: S607 - make from PATH
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr
    compose_call = result.stdout.strip().splitlines()[-1].split()
    ps_args = compose_call[compose_call.index("ps") + 1 :]
    assert "-a" in ps_args or "--all" in ps_args, compose_call


def _make_backup(
    tmp_path: Path, *variables: str, target: str = "backup", backup_dir: str | None = None
) -> subprocess.CompletedProcess[str]:
    """Run a backup target against a scratch compose directory; DOCKER=echo records the compose call."""
    environment = {key: value for key, value in os.environ.items() if key != "BACKUP_DIR"}
    if backup_dir is not None:
        environment["BACKUP_DIR"] = backup_dir
    return subprocess.run(  # noqa: S603 - fixed arguments
        [  # noqa: S607 - make from PATH
            "make",
            target,
            "DOCKER=echo",
            f"COMPOSE_FILE={tmp_path / 'deploy' / 'docker-compose.yml'}",
            *variables,
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
        env=environment,
    )


@pytest.mark.skipif(shutil.which("make") is None, reason="make is not installed")
def test_backup_creates_the_directory_from_deploy_env_relative_to_deploy(tmp_path: Path) -> None:
    (tmp_path / "deploy").mkdir()
    (tmp_path / "deploy" / ".env").write_text("WEB_PORT=8080\nBACKUP_DIR='./nightly'\n")
    result = _make_backup(tmp_path, "BACKUP_HOST_OS=Darwin")
    assert result.returncode == 0, result.stderr
    assert (tmp_path / "deploy" / "nightly").is_dir()
    assert "--profile ops run --rm backup" in result.stdout


@pytest.mark.skipif(shutil.which("make") is None, reason="make is not installed")
def test_backup_dir_from_the_environment_wins_and_defaults_apply(tmp_path: Path) -> None:
    (tmp_path / "deploy").mkdir()
    (tmp_path / "deploy" / ".env").write_text("BACKUP_DIR=./from-env-file\n")
    chosen = tmp_path / "elsewhere"
    result = _make_backup(tmp_path, "BACKUP_HOST_OS=Darwin", target="backup-dir", backup_dir=str(chosen))
    assert result.returncode == 0, result.stderr
    assert chosen.is_dir()
    assert not (tmp_path / "deploy" / "from-env-file").exists()

    (tmp_path / "deploy" / ".env").write_text("WEB_PORT=8080\n")
    assert _make_backup(tmp_path, "BACKUP_HOST_OS=Darwin", target="backup-dir").returncode == 0
    assert (tmp_path / "deploy" / "backups").is_dir()


# deploy/.env lines and the directory `docker compose config` resolves for ${BACKUP_DIR} (checked with Docker
# Compose v2): an unquoted value ends at ` #` (inline comment), a quoted value keeps everything inside its
# quotes.
@pytest.mark.skipif(shutil.which("make") is None, reason="make is not installed")
@pytest.mark.parametrize(
    ("line", "expected"),
    [
        ("BACKUP_DIR=./nightly # kept 14 days", "nightly"),
        ('BACKUP_DIR="./dbl#x" # comment', "dbl#x"),
        ("BACKUP_DIR=./a#b", "a#b"),
        ("BACKUP_DIR='./single q'", "single q"),
    ],
)
def test_backup_dir_reads_deploy_env_like_compose(tmp_path: Path, line: str, expected: str) -> None:
    (tmp_path / "deploy").mkdir()
    (tmp_path / "deploy" / ".env").write_text(f"WEB_PORT=8080\n{line}\n")
    result = _make_backup(tmp_path, "BACKUP_HOST_OS=Darwin", target="backup-dir")
    assert result.returncode == 0, result.stderr
    created = sorted(path.name for path in (tmp_path / "deploy").iterdir() if path.is_dir())
    assert created == [expected]


@pytest.mark.skipif(shutil.which("make") is None, reason="make is not installed")
@pytest.mark.skipif(os.geteuid() == 0, reason="as root the target fixes the owner itself")
def test_backup_dir_fix_command_is_shell_quoted(tmp_path: Path) -> None:
    """The printed command must act on the one directory even when its path holds a space."""
    target = tmp_path / "with space" / "backups"
    result = _make_backup(tmp_path, "BACKUP_HOST_OS=Linux", target="backup-dir", backup_dir=str(target))
    assert result.returncode != 0
    command = next(line for line in result.stderr.splitlines() if "sudo install" in line)
    assert shlex.split(command.split("Fix once with: ", 1)[1])[-1] == str(target)


@pytest.mark.skipif(shutil.which("make") is None, reason="make is not installed")
@pytest.mark.skipif(os.geteuid() == 0, reason="as root the target fixes the owner itself")
def test_backup_on_linux_explains_how_to_create_the_directory(tmp_path: Path) -> None:
    """Docker would create the missing directory owned by root, unwritable for uid 10001: stop before that."""
    (tmp_path / "deploy").mkdir()
    target = tmp_path / "deploy" / "backups"
    result = _make_backup(tmp_path, "BACKUP_HOST_OS=Linux")
    assert result.returncode != 0
    assert "does not exist" in result.stderr
    assert f"sudo install -d -o 10001 -g 10001 -m 0700 {target}" in result.stderr.replace("/./", "/")
    assert "--profile ops run" not in result.stdout, "the backup job must not start"
    assert not target.exists()

    target.mkdir()
    result = _make_backup(tmp_path, "BACKUP_HOST_OS=Linux")
    assert result.returncode != 0
    assert f"is owned by uid {os.getuid()}" in result.stderr
    assert "sudo chown 10001:10001" in result.stderr
    assert "--profile ops run" not in result.stdout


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
