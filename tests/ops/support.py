"""Helpers shared by the deployment and operations tests."""

from __future__ import annotations

import importlib.util
import re
import sys
from dataclasses import dataclass, field
from pathlib import Path
from types import ModuleType

REPO_ROOT = Path(__file__).resolve().parents[2]
DEPLOY_DIR = REPO_ROOT / "deploy"

_ASSIGNMENT = re.compile(r"^(?P<comment>#\s*)?(?P<key>[A-Z][A-Z0-9_]*)=(?P<value>.*)$")


@dataclass
class EnvFile:
    """Assignments of a docker-compose style env file: active lines and documented (commented) ones."""

    active: dict[str, str] = field(default_factory=dict)
    commented: dict[str, str] = field(default_factory=dict)

    @property
    def documented(self) -> set[str]:
        return set(self.active) | set(self.commented)


def unquote(value: str) -> str:
    """Compose env-file semantics for the forms the examples use: 'literal', "literal" or bare."""
    value = value.strip()
    if len(value) >= 2 and value[0] == value[-1] and value[0] in {"'", '"'}:
        return value[1:-1]
    return value


def parse_env(text: str) -> EnvFile:
    parsed = EnvFile()
    for line in text.splitlines():
        match = _ASSIGNMENT.match(line.strip())
        if match is None:
            continue
        target = parsed.commented if match["comment"] else parsed.active
        target[match["key"]] = unquote(match["value"])
    return parsed


def load_deploy_module(name: str) -> ModuleType:
    """Import a script from deploy/ (not a package) as a module."""
    path = DEPLOY_DIR / f"{name}.py"
    spec = importlib.util.spec_from_file_location(f"stockwright_deploy_{name}", path)
    assert spec is not None
    assert spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module
