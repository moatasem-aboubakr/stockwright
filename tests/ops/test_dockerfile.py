"""Lint-style rules for deploy/Dockerfile and the .dockerignore allow-list (hadolint runs in CI as well)."""

from __future__ import annotations

import fnmatch
import json
import re
from dataclasses import dataclass, field

import pytest

from .support import DEPLOY_DIR, REPO_ROOT

DOCKERFILE = DEPLOY_DIR / "Dockerfile"
DOCKERIGNORE = REPO_ROOT / ".dockerignore"


@dataclass
class Stage:
    name: str
    base: str
    instructions: list[tuple[str, str]] = field(default_factory=list)

    def all(self, keyword: str) -> list[str]:
        return [args for kw, args in self.instructions if kw == keyword]


def parse() -> tuple[dict[str, str], list[Stage]]:
    """Global ARG defaults and the stages, with line continuations joined and comments dropped."""
    logical: list[str] = []
    buffer = ""
    for raw in DOCKERFILE.read_text(encoding="utf-8").splitlines():
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            continue
        if stripped.endswith("\\"):
            buffer += stripped[:-1] + " "
            continue
        logical.append(buffer + stripped)
        buffer = ""
    args: dict[str, str] = {}
    stages: list[Stage] = []
    for line in logical:
        keyword, _, rest = line.partition(" ")
        keyword = keyword.upper()
        if keyword == "FROM":
            parts = rest.split()
            base = parts[0]
            for name, value in args.items():
                base = base.replace(f"${{{name}}}", value)
            stages.append(Stage(name=parts[2] if len(parts) == 3 else "", base=base))
        elif not stages and keyword == "ARG":
            name, _, default = rest.partition("=")
            args[name] = default
        elif stages:
            stages[-1].instructions.append((keyword, rest))
    return args, stages


@pytest.fixture(scope="module")
def stages() -> dict[str, Stage]:
    return {stage.name: stage for stage in parse()[1]}


def test_stage_layout_and_default_target(stages: dict[str, Stage]) -> None:
    assert list(stages) == ["uv", "builder", "web-build", "web", "runtime"]
    # The last stage is what a plain `docker build` produces: the Python runtime, never the node toolchain.
    assert parse()[1][-1].name == "runtime"


def test_python_base_is_pinned_by_digest(stages: dict[str, Stage]) -> None:
    for name in ("builder", "runtime"):
        assert re.fullmatch(r"python:3\.12-slim@sha256:[0-9a-f]{64}", stages[name].base), name
    assert re.fullmatch(r"ghcr\.io/astral-sh/uv:\d+\.\d+\.\d+", stages["uv"].base)


def test_runtime_runs_as_non_root_with_writable_volume_only(stages: dict[str, Stage]) -> None:
    runtime = stages["runtime"]
    assert runtime.all("USER") == ["10001:10001"]
    assert runtime.all("VOLUME") == ['["/var/stockwright"]']
    env = " ".join(runtime.all("ENV"))
    for expected in (
        "STOCKWRIGHT_MIGRATIONS_DIR=/app/migrations",
        "STOCKWRIGHT_ARTIFACT_DIR=/var/stockwright/artifacts",
        "STOCKWRIGHT_EMAIL_OUTBOX_DIR=/var/stockwright/outbox",
        "HF_HUB_OFFLINE=1",
        "PYTHONDONTWRITEBYTECODE=1",
    ):
        assert expected in env
    # Caches that libraries write at run time point into the tmpfs or the volume, never the read-only image.
    assert "NUMBA_CACHE_DIR=/tmp/" in env
    assert "XDG_CACHE_HOME=/tmp/" in env


def test_runtime_entrypoint_command_and_healthcheck(stages: dict[str, Stage]) -> None:
    runtime = stages["runtime"]
    assert json.loads(runtime.all("ENTRYPOINT")[0]) == ["stockwright"]
    command = json.loads(runtime.all("CMD")[0])
    assert command[0] == "api"
    assert "0.0.0.0" in command  # noqa: S104 - the container must listen on its own interfaces
    healthcheck = runtime.all("HEALTHCHECK")[0]
    assert "/app/deploy/healthcheck.py" in healthcheck
    assert stages["web"].all("HEALTHCHECK")


def test_runtime_contains_migrations_and_libgomp(stages: dict[str, Stage]) -> None:
    runtime = stages["runtime"]
    copies = runtime.all("COPY")
    assert "migrations/ /app/migrations/" in copies
    assert "alembic.ini /app/alembic.ini" in copies
    run = " ".join(runtime.all("RUN"))
    assert "libgomp1" in run
    assert "--no-install-recommends" in run
    assert "rm -rf /var/lib/apt/lists/*" in run


def test_foundation_model_extra_is_opt_in(stages: dict[str, Stage]) -> None:
    builder = stages["builder"]
    assert "INSTALL_TSFM=false" in builder.all("ARG")
    run = " ".join(builder.all("RUN"))
    assert "--locked" in run
    assert "--no-default-groups" in run  # no dev or experiments group in the image
    assert "--no-dev" not in run
    assert run.count("--extra tsfm") == 2  # only inside the INSTALL_TSFM=true branches
    assert '[ "${INSTALL_TSFM}" = "true" ]' in run


def test_web_stages(stages: dict[str, Stage]) -> None:
    build = stages["web-build"]
    run = " ".join(build.all("RUN"))
    assert "npm ci" in run
    assert "npm run build" in run
    assert "dist/index.html" in run
    web = stages["web"]
    assert web.base.startswith("nginxinc/nginx-unprivileged:")
    assert "--from=web-build /web/dist/ /usr/share/nginx/html/" in web.all("COPY")
    assert web.all("USER") == ["101:101"]


def test_no_remote_add_and_no_secret_like_env(stages: dict[str, Stage]) -> None:
    for stage in stages.values():
        assert not stage.all("ADD"), f"{stage.name}: use COPY (ADD fetches URLs and unpacks archives)"
        for env in stage.all("ENV") + stage.all("ARG"):
            assert not re.search(r"(PASSWORD|SECRET|TOKEN|DATABASE_URL)\w*=", env), env


def test_labels_hold_no_hardcoded_urls(stages: dict[str, Stage]) -> None:
    """The repository has no canonical public URL; a guessed one would publish wrong (and personal) data in
    every image. Registries and CI can add org.opencontainers.image.source at build time."""
    for stage in stages.values():
        for label in stage.all("LABEL"):
            assert "://" not in label, f"{stage.name}: {label}"


def _ignored(path: str, patterns: list[str]) -> bool:
    """Docker's .dockerignore semantics for the patterns used here: last match wins, ! re-includes."""
    ignored = False
    for pattern in patterns:
        negate = pattern.startswith("!")
        body = pattern[1:] if negate else pattern
        body = body.rstrip("/")
        prefixes = [path] + [path.rsplit("/", i)[0] for i in range(1, path.count("/") + 1)]
        candidates = [body, body.removeprefix("**/")]
        if any(fnmatch.fnmatchcase(p, c) for p in prefixes for c in candidates) or (
            body.startswith("**/")
            and any(fnmatch.fnmatchcase(p.rsplit("/", 1)[-1], body[3:]) for p in prefixes)
        ):
            ignored = not negate
    return ignored


def test_every_copied_path_exists_and_is_in_the_build_context(stages: dict[str, Stage]) -> None:
    patterns = [
        line.strip()
        for line in DOCKERIGNORE.read_text().splitlines()
        if line.strip() and not line.startswith("#")
    ]
    for stage in stages.values():
        for copy in stage.all("COPY"):
            if copy.startswith("--from="):
                continue
            *sources, _destination = copy.split()
            for source in sources:
                if source.startswith("web/") and not (REPO_ROOT / "web").exists():
                    continue  # the web stage is only built once the frontend exists
                assert (REPO_ROOT / source).exists(), f"COPY source {source} does not exist"
                assert not _ignored(source.rstrip("/"), patterns), f"{source} is excluded by .dockerignore"


def test_dockerignore_excludes_secrets_and_local_state() -> None:
    patterns = [line.strip() for line in DOCKERIGNORE.read_text().splitlines() if line.strip()]
    for path in (
        "deploy/.env",
        "deploy/.env.postgres",
        "deploy/.env.migrate",
        ".venv/bin/python",
        "data/interim/online_retail_ii.parquet",
        "web/node_modules/react/index.js",
        "src/stockwright/__pycache__/cli.cpython-312.pyc",
        ".git/config",
    ):
        assert _ignored(path, patterns), f"{path} would be sent to the build context"
    for path in ("src/stockwright/cli.py", "migrations/env.py", "uv.lock", "deploy/healthcheck.py"):
        assert not _ignored(path, patterns), f"{path} must be in the build context"
