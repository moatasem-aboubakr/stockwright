"""Static checks of deploy/docker-compose.yml (CI additionally runs `docker compose config`)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

import pytest

from .support import DEPLOY_DIR, REPO_ROOT

yaml = pytest.importorskip("yaml", reason="PyYAML is needed to parse the compose file")

COMPOSE_FILE = DEPLOY_DIR / "docker-compose.yml"
APP_SERVICES = ("migrate", "api", "worker", "seed-demo")
LONG_RUNNING = ("postgres", "api", "worker", "web")
PRIVILEGED_JOBS = ("postgres", "migrate", "backup", "restore")


@pytest.fixture(scope="module")
def compose() -> dict[str, Any]:
    document = yaml.safe_load(COMPOSE_FILE.read_text(encoding="utf-8"))
    assert isinstance(document, dict)
    return document


@pytest.fixture(scope="module")
def services(compose: dict[str, Any]) -> dict[str, dict[str, Any]]:
    result: dict[str, dict[str, Any]] = compose["services"]
    return result


def test_expected_services_and_profiles(services: dict[str, dict[str, Any]]) -> None:
    assert set(services) == {"postgres", "migrate", "api", "worker", "web", "seed-demo", "backup", "restore"}
    assert services["seed-demo"]["profiles"] == ["demo"]
    assert services["backup"]["profiles"] == ["ops"]
    assert services["restore"]["profiles"] == ["ops"]
    for name in ("postgres", "migrate", "api", "worker", "web"):
        assert "profiles" not in services[name], f"{name} must start by default"


def test_only_web_publishes_a_port_and_only_on_loopback(services: dict[str, dict[str, Any]]) -> None:
    published = {name: svc["ports"] for name, svc in services.items() if svc.get("ports")}
    assert set(published) == {"web"}
    for mapping in published["web"]:
        assert str(mapping).startswith("127.0.0.1:"), mapping


def test_every_service_is_hardened(services: dict[str, dict[str, Any]]) -> None:
    for name, svc in services.items():
        assert svc.get("read_only") is True, f"{name}: read_only"
        assert svc.get("cap_drop") == ["ALL"], f"{name}: cap_drop"
        assert "no-new-privileges:true" in svc.get("security_opt", []), f"{name}: no-new-privileges"
        tmpfs = [str(t) for t in svc.get("tmpfs", [])]
        assert any(t.startswith("/tmp:") for t in tmpfs), f"{name}: tmpfs /tmp"  # noqa: S108 - container path
        assert svc.get("logging", {}).get("options", {}).get("max-size"), f"{name}: log rotation"
    # Only postgres gets capabilities back (its entrypoint prepares PGDATA as root, then drops privileges).
    assert {name for name, svc in services.items() if svc.get("cap_add")} == {"postgres"}


def test_application_containers_run_as_the_image_user(services: dict[str, dict[str, Any]]) -> None:
    for name in (*APP_SERVICES, "backup", "restore"):
        assert services[name]["user"] == "10001:10001", name
    assert services["web"]["user"] == "101:101"
    for name in APP_SERVICES:
        assert services[name]["init"] is True, f"{name}: init reaps job child processes"
        assert {"stockwright-data:/var/stockwright"} <= set(services[name]["volumes"])


def test_secrets_come_only_from_env_files(services: dict[str, dict[str, Any]]) -> None:
    for name, svc in services.items():
        environment = svc.get("environment", {})
        assert isinstance(environment, dict), f"{name}: use the mapping form"
        for key in environment:
            assert not any(word in key for word in ("PASSWORD", "SECRET", "TOKEN", "DATABASE_URL")), (
                f"{name}: {key} must come from an env file, not the compose file"
            )


# Least privilege: the env files each container receives (ARCHITECTURE §10, RUNBOOK "Configuration").
EXPECTED_ENV_FILES = {
    "postgres": [".env.postgres"],
    "backup": [".env.postgres"],
    "restore": [".env.postgres"],
    # The owner-role URL only: not the runtime secrets (.env), not the superuser/api passwords.
    "migrate": [".env.migrate"],
    "api": [".env"],
    "worker": [".env"],
    "seed-demo": [".env"],
}


def test_each_container_receives_only_the_env_files_it_needs(services: dict[str, dict[str, Any]]) -> None:
    received = {name: svc.get("env_file", []) for name, svc in services.items()}
    assert received == {**EXPECTED_ENV_FILES, "web": []}
    for name in PRIVILEGED_JOBS:
        assert ".env" not in received[name], f"{name} must not receive the runtime secrets"


def test_env_files_named_in_compose_have_examples(services: dict[str, dict[str, Any]]) -> None:
    for svc in services.values():
        for name in svc.get("env_file", []):
            assert (DEPLOY_DIR / f"{name}.example").is_file(), f"deploy/{name}.example is missing"
    ignored = (DEPLOY_DIR / ".gitignore").read_text().splitlines()
    for name in (".env", ".env.postgres", ".env.migrate"):
        assert name in ignored, f"deploy/.gitignore must exclude {name}"
        assert f"!{name}.example" in ignored, f"deploy/{name}.example must stay tracked"


def test_start_order(services: dict[str, dict[str, Any]]) -> None:
    def conditions(name: str) -> dict[str, str]:
        return {dep: spec["condition"] for dep, spec in services[name]["depends_on"].items()}

    assert conditions("migrate") == {"postgres": "service_healthy"}
    expected_app = {"postgres": "service_healthy", "migrate": "service_completed_successfully"}
    assert conditions("api") == expected_app
    assert conditions("worker") == expected_app
    assert conditions("web") == {"api": "service_healthy"}
    assert conditions("seed-demo") == {"migrate": "service_completed_successfully"}


def test_health_checks_restart_policies_and_limits(services: dict[str, dict[str, Any]]) -> None:
    for name in LONG_RUNNING:
        svc = services[name]
        assert svc["restart"] == "unless-stopped", name
        assert svc["healthcheck"]["test"], name
        assert "disable" not in svc["healthcheck"], name
    for name in ("migrate", "seed-demo", "backup", "restore"):
        assert services[name]["restart"] == "no", name
    for name, svc in services.items():
        if name in ("backup", "restore"):
            continue
        limits = svc["deploy"]["resources"]["limits"]
        assert limits.get("cpus"), name
        assert limits.get("memory"), name
    assert services["api"]["healthcheck"]["test"][-1] == "api"
    assert services["worker"]["healthcheck"]["test"][-1] == "worker"
    # A database whose bootstrap failed (no Stockwright roles) must never count as healthy.
    postgres_check = services["postgres"]["healthcheck"]["test"][-1]
    assert "pg_isready" in postgres_check
    assert "rolname = 'stockwright_api'" in postgres_check


def test_worker_gets_time_to_finish_or_release_its_job(services: dict[str, dict[str, Any]]) -> None:
    grace = services["worker"]["stop_grace_period"]
    assert grace.endswith("s")
    assert int(grace[:-1]) > 30


def test_images_are_pinned(services: dict[str, dict[str, Any]]) -> None:
    for name in ("postgres", "backup", "restore"):
        image = services[name]["image"]
        assert image.startswith("postgres:17"), name
        assert "@sha256:" in image, name
    assert len({services[name]["image"] for name in ("postgres", "backup", "restore")}) == 1


def test_postgres_bootstrap_wiring(services: dict[str, dict[str, Any]]) -> None:
    postgres = services["postgres"]
    mounts = {m.split(":")[1]: m.split(":")[0] for m in postgres["volumes"] if m.startswith("./")}
    assert mounts["/docker-entrypoint-initdb.d/10-stockwright.sh"] == "./postgres/init.sh"
    # init.sql needs the passwords init.sh provides, so it must not be picked up by the entrypoint itself.
    init_sql_target = next(target for target, source in mounts.items() if source == "./postgres/init.sql")
    assert not init_sql_target.startswith("/docker-entrypoint-initdb.d")
    assert postgres["environment"]["STOCKWRIGHT_INIT_SQL"] == init_sql_target
    assert postgres["environment"]["POSTGRES_DB"] == "stockwright"


def test_bind_mounts_and_build_contexts_exist(services: dict[str, dict[str, Any]]) -> None:
    for name, svc in services.items():
        for mount in svc.get("volumes", []):
            source = mount.split(":")[0]
            if source.startswith("./") and "${" not in source:
                assert (DEPLOY_DIR / source).exists(), f"{name}: {source} does not exist"
        build = svc.get("build")
        if build:
            context = (DEPLOY_DIR / build["context"]).resolve()
            assert context == REPO_ROOT
            assert (context / build["dockerfile"]).is_file()
            stages = _dockerfile_stages(context / build["dockerfile"])
            assert build["target"] in stages, f"{name}: unknown target {build['target']}"


def test_database_network_is_internal(compose: dict[str, Any], services: dict[str, dict[str, Any]]) -> None:
    assert compose["networks"]["db"]["internal"] is True
    assert services["postgres"]["networks"] == ["db"]
    assert services["web"]["networks"] == ["edge"]
    assert set(compose["volumes"]) == {"postgres-data", "stockwright-data"}


def test_backup_jobs_use_the_shipped_scripts(services: dict[str, dict[str, Any]]) -> None:
    for name, script in (("backup", "backup.sh"), ("restore", "restore.sh")):
        entrypoint = services[name]["entrypoint"]
        assert entrypoint[-1] == f"/opt/stockwright/backup/{script}"
        assert (DEPLOY_DIR / "backup" / script).is_file()
    assert "stockwright-data:/var/stockwright:ro" in services["backup"]["volumes"]


def _dockerfile_stages(path: Path) -> set[str]:
    stages = set()
    for line in path.read_text().splitlines():
        parts = line.split()
        if len(parts) >= 4 and parts[0].upper() == "FROM" and parts[-2].upper() == "AS":
            stages.add(parts[-1])
    return stages
