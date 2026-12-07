"""Build the Kaggle bundle dataset and kernel directories (nothing is uploaded here; see push.py).

    python kaggle/build.py --run-id full-20261207 [--profile full|smoke] [--package auto|uv|build|source-zip]

Output in ``kaggle/build/<run_id>/`` (gitignored):

    dataset/   bundle.json, dataset-metadata.template.json, the package (wheel, or a source zip when no
               wheel builder is usable offline), requirements/cpu.txt and requirements/gpu.txt (hash-pinned,
               exported from uv.lock with ``uv export --frozen``; the GPU file leaves out torch, which the GPU
               kernel installs from the PyTorch CUDA index matching the driver), code/experiments/
    kernels/<name>/  kernel.py (kaggle/kernel_runner.py with its spec filled in) and
               kernel-metadata.template.json (private, internet on, GPU only for the Chronos kernel)
    build.json  what was built, from which commit, and the runtime estimate when ``--estimate-from`` is given

Metadata files are templates with ``${KAGGLE_USERNAME}``; push.py renders them for the authenticated user.
The build fails if any produced file looks like it holds a credential or a local home-directory path.
"""

from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path
from typing import Any, Final

sys.path.insert(0, str(Path(__file__).resolve().parent))

from common import (
    BUILD_ROOT,
    KAGGLE_DIR,
    REPO_ROOT,
    KernelSpec,
    dataset_metadata_template,
    kernel_metadata_template,
    kernel_specs,
    write_json,
)

PROFILES: Final[dict[str, str]] = {
    "full": "experiments/config/full.json",
    "smoke": "experiments/config/smoke.json",
}
PYTHON: Final[str] = "3.12"
TORCH_INDEXES: Final[list[list[Any]]] = [
    ["https://download.pytorch.org/whl/cu130", 580],
    ["https://download.pytorch.org/whl/cu128", 570],
    ["https://download.pytorch.org/whl/cu126", 560],
]
SECRET_PATTERNS: Final[tuple[re.Pattern[str], ...]] = (
    re.compile(r"KAGGLE_KEY\s*[=:]"),
    re.compile(r'"key"\s*:\s*"[0-9a-f]{20,}"'),
    re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----"),
    re.compile(r"\bghp_[A-Za-z0-9]{20,}"),
    re.compile(r"\bhf_[A-Za-z0-9]{30,}"),
    re.compile(r"\bKGAT_[A-Za-z0-9]{16,}"),
    re.compile(r"(?:/Users|/home)/[A-Za-z0-9._-]+/"),
)
TEXT_SUFFIXES: Final[frozenset[str]] = frozenset({".py", ".json", ".txt", ".md", ".toml", ".cfg"})
# uv refuses ``--frozen`` when either of these is set in the environment (CI sets UV_LOCKED=1 globally).
UV_LOCK_MODE_ENV: Final[frozenset[str]] = frozenset({"UV_LOCKED", "UV_FROZEN"})


def sha256_file(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def uv_executable() -> str:
    found = shutil.which("uv")
    if found is None:
        raise SystemExit("uv is required to export the pinned requirements from uv.lock")
    return found


def uv_version() -> str:
    out = subprocess.run([uv_executable(), "--version"], capture_output=True, text=True, check=True)  # noqa: S603
    return out.stdout.split()[1]


def git_state() -> tuple[str | None, bool | None]:
    from experiments.pipeline.runctx import git_info  # noqa: PLC0415 - repo root is on sys.path via common

    info = git_info()
    return info.get("commit"), info.get("dirty")


# ------------------------------------------------------------------------------------------------ package


def build_package(dest: Path, mode: str) -> dict[str, str]:
    """Build the stockwright wheel (uv build, then python -m build) or zip the source tree as a fallback."""
    dest.mkdir(parents=True, exist_ok=True)
    attempts = ("uv", "build", "source-zip") if mode == "auto" else (mode,)
    for attempt in attempts:
        if attempt == "uv" and shutil.which("uv"):
            result = subprocess.run(  # noqa: S603 - fixed argv
                [uv_executable(), "build", "--wheel", "--out-dir", str(dest), str(REPO_ROOT)],
                capture_output=True,
                text=True,
                check=False,
            )
            if result.returncode == 0:
                return _wheel(dest)
            print(f"uv build failed ({result.stderr.strip()[-300:]}); trying the next builder")
        elif attempt == "build":
            result = subprocess.run(  # noqa: S603 - fixed argv
                [sys.executable, "-m", "build", "--wheel", "--outdir", str(dest), str(REPO_ROOT)],
                capture_output=True,
                text=True,
                check=False,
            )
            if result.returncode == 0:
                return _wheel(dest)
            print("python -m build is not usable here; trying the next builder")
        elif attempt == "source-zip":
            return _source_zip(dest)
    raise SystemExit(f"no package builder succeeded (tried {attempts})")


def _wheel(dest: Path) -> dict[str, str]:
    wheels = sorted(dest.glob("stockwright-*.whl"))
    if len(wheels) != 1:
        raise SystemExit(f"expected one stockwright wheel in {dest}, found {wheels}")
    return {"kind": "wheel", "path": f"package/{wheels[0].name}"}


def _source_zip(dest: Path) -> dict[str, str]:
    """pyproject.toml, README, LICENSE and src/stockwright, installable with ``pip install <dir>``."""
    target = dest / "stockwright-source.zip"
    with zipfile.ZipFile(target, "w", zipfile.ZIP_DEFLATED) as zf:
        for name in ("pyproject.toml", "README.md", "LICENSE"):
            zf.write(REPO_ROOT / name, name)
        for path in sorted((REPO_ROOT / "src" / "stockwright").rglob("*")):
            if path.is_file() and "__pycache__" not in path.parts and path.suffix != ".pyc":
                zf.write(path, path.relative_to(REPO_ROOT).as_posix())
    return {"kind": "source-zip", "path": f"package/{target.name}"}


# ------------------------------------------------------------------------------------------- requirements


def export_requirements(*, tsfm: bool) -> str:
    argv = [
        uv_executable(),
        "export",
        # CI runners force colour (FORCE_COLOR, CLICOLOR_FORCE); coloured "# via" lines would end up in the
        # requirements file, where pip cannot parse them.
        "--color",
        "never",
        "--frozen",
        "--format",
        "requirements-txt",
        "--no-emit-project",
        "--no-dev",
        "--group",
        "experiments",
        "--no-header",
    ]
    if tsfm:
        argv += ["--extra", "tsfm"]
    env = {k: v for k, v in os.environ.items() if k not in UV_LOCK_MODE_ENV}
    out = subprocess.run(argv, cwd=REPO_ROOT, env=env, capture_output=True, text=True, check=False)  # noqa: S603
    if out.returncode != 0:
        raise SystemExit(f"uv export failed: {out.stderr.strip()[-500:]}")
    return out.stdout


def split_requirements(text: str) -> list[list[str]]:
    """Requirement entries (a pin line plus its ``--hash`` continuation lines)."""
    entries: list[list[str]] = []
    for line in text.splitlines():
        if not line.strip() or line.lstrip().startswith("#"):
            continue
        if line.startswith((" ", "\t")) and entries:
            entries[-1].append(line)
        else:
            entries.append([line])
    return entries


def package_name(entry: list[str]) -> str:
    return re.split(r"[=<>!~ ;\[]", entry[0].strip(), maxsplit=1)[0].lower()


def without_torch(text: str) -> tuple[str, str]:
    """Drop torch, triton and the CUDA wheels; return the remaining requirements and the torch version."""
    kept, version = [], ""
    for entry in split_requirements(text):
        name = package_name(entry)
        if name == "torch":
            version = entry[0].split("==", 1)[1].split()[0].strip(" \\;")
        if name in ("torch", "triton") or name.startswith(("nvidia-", "cuda-")):
            continue
        kept.append("\n".join(entry))
    if not version:
        raise SystemExit("torch is not pinned in uv.lock; the tsfm extra is required for the GPU kernel")
    return "\n".join(kept) + "\n", version


# ------------------------------------------------------------------------------------------------ assembly


def copy_code(dest: Path) -> None:
    source = REPO_ROOT / "experiments"
    for path in sorted(source.rglob("*")):
        relative = path.relative_to(source)
        if not path.is_file() or relative.parts[0] == "runs" or "__pycache__" in relative.parts:
            continue
        if path.suffix not in (".py", ".json", ".md"):
            continue
        target = dest / "experiments" / relative
        target.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, target)


def kernel_spec_document(
    spec: KernelSpec, *, run_id: str, config: str, uv: str, torch_version: str
) -> dict[str, Any]:
    return {
        "kernel": spec.name,
        "run_id": run_id,
        "config": config,
        "overrides": [],
        "analysis": spec.analysis,
        "stages": list(spec.stages),
        "models": list(spec.models),
        "tenants": list(spec.tenants),
        "gpu": spec.gpu,
        "python": PYTHON,
        "uv_version": uv,
        "torch": {"version": torch_version, "indexes": TORCH_INDEXES},
    }


def write_kernel(directory: Path, spec: KernelSpec, document: dict[str, Any]) -> None:
    directory.mkdir(parents=True, exist_ok=True)
    template = (KAGGLE_DIR / "kernel_runner.py").read_text(encoding="utf-8")
    marker = 'SPEC_JSON = "{}"'
    if template.count(marker) != 1:
        raise SystemExit("kernel_runner.py must contain exactly one SPEC_JSON placeholder")
    rendered = template.replace(marker, f"SPEC_JSON = {json.dumps(json.dumps(document, sort_keys=True))}")
    (directory / "kernel.py").write_text(rendered, encoding="utf-8")
    write_json(directory / "kernel-metadata.template.json", kernel_metadata_template(spec))


def scan_for_secrets(root: Path) -> list[str]:
    """Files under ``root`` whose text matches a credential or home-directory pattern."""
    findings = []
    for path in sorted(root.rglob("*")):
        if path.is_file() and path.suffix in TEXT_SUFFIXES:
            text = path.read_text(encoding="utf-8", errors="replace")
            for pattern in SECRET_PATTERNS:
                if pattern.search(text):
                    findings.append(f"{path.relative_to(root)}: {pattern.pattern}")
    if any(p.name in ("kaggle.json", "access_token", ".env") for p in root.rglob("*")):
        findings.append("a credential file name is present in the build")
    return findings


def build(
    run_id: str, *, profile: str, package_mode: str, with_chronos: bool, estimate_from: str | None
) -> Path:
    from experiments.pipeline.runctx import validate_run_id  # noqa: PLC0415 - repo root is on sys.path

    validate_run_id(run_id)
    root = BUILD_ROOT / run_id
    if root.exists():
        shutil.rmtree(root)
    dataset = root / "dataset"
    package = build_package(dataset / "package", package_mode)
    cpu = export_requirements(tsfm=False)
    gpu, torch_version = without_torch(export_requirements(tsfm=True))
    (dataset / "requirements").mkdir(parents=True)
    (dataset / "requirements" / "cpu.txt").write_text(cpu, encoding="utf-8")
    (dataset / "requirements" / "gpu.txt").write_text(gpu, encoding="utf-8")
    copy_code(dataset / "code")
    write_json(dataset / "dataset-metadata.template.json", dataset_metadata_template())
    commit, dirty = git_state()
    files = {
        p.relative_to(dataset).as_posix(): sha256_file(p)
        for p in sorted(dataset.rglob("*"))
        if p.is_file() and p.name != "dataset-metadata.template.json"
    }
    bundle = {
        "run_id": run_id,
        "profile": profile,
        "built_at": dt.datetime.now(dt.UTC).isoformat(timespec="seconds"),
        "git_commit": commit,
        "git_dirty": dirty,
        "python": PYTHON,
        "package": package,
        "requirements": {"cpu": "requirements/cpu.txt", "gpu": "requirements/gpu.txt"},
        "torch_version": torch_version,
        "files": files,
    }
    write_json(dataset / "bundle.json", bundle)
    uv = uv_version()
    specs = kernel_specs(with_chronos=with_chronos and profile == "full")
    for spec in specs:
        document = kernel_spec_document(
            spec, run_id=run_id, config=PROFILES[profile], uv=uv, torch_version=torch_version
        )
        write_kernel(root / "kernels" / spec.name, spec, document)
    summary: dict[str, Any] = {
        "run_id": run_id,
        "profile": profile,
        "git_commit": commit,
        "git_dirty": dirty,
        "package": package,
        "kernels": [
            {
                "name": s.name,
                "slug": s.slug,
                "gpu": s.gpu,
                "models": list(s.models),
                "tenants": list(s.tenants),
                "analysis_stages": list(s.stages) if s.analysis else [],
                "sources": list(s.sources),
            }
            for s in specs
        ],
    }
    if estimate_from:
        summary["estimate"] = runtime_estimate(estimate_from, summary["kernels"])
    write_json(root / "build.json", summary)
    findings = scan_for_secrets(root)
    if findings:
        shutil.rmtree(root)
        raise SystemExit(
            "refusing to keep a build that may contain secrets or local paths:\n" + "\n".join(findings)
        )
    return root


def runtime_estimate(run_id: str, kernels: list[dict[str, Any]]) -> dict[str, Any]:
    """Per-kernel Kaggle hours scaled from a measured (smoke) run's timings."""
    from experiments.pipeline.estimate import estimate, per_kernel  # noqa: PLC0415
    from experiments.pipeline.runctx import DEFAULT_RUNS_DIR, RunContext  # noqa: PLC0415

    result = estimate(RunContext.open(DEFAULT_RUNS_DIR / run_id))
    return {"per_kernel": per_kernel(result, kernels), "detail": result}


def default_run_id(profile: str) -> str:
    commit, _ = git_state()
    return f"{profile}-{dt.datetime.now(dt.UTC):%Y%m%d}-{(commit or 'nogit')[:7]}"


def main() -> None:
    parser = argparse.ArgumentParser(description="Build the Kaggle bundle dataset and kernels.")
    parser.add_argument("--run-id", default=None)
    parser.add_argument("--profile", choices=sorted(PROFILES), default="full")
    parser.add_argument("--package", choices=("auto", "uv", "build", "source-zip"), default="auto")
    parser.add_argument("--no-chronos", action="store_true", help="leave out the GPU foundation-model kernel")
    parser.add_argument(
        "--estimate-from", default=None, help="run id of a local (smoke) run to scale timings from"
    )
    args = parser.parse_args()
    run_id = args.run_id or default_run_id(args.profile)
    root = build(
        run_id,
        profile=args.profile,
        package_mode=args.package,
        with_chronos=not args.no_chronos,
        estimate_from=args.estimate_from,
    )
    print(f"built {root}")
    print(
        json.dumps(
            json.loads((root / "build.json").read_text()).get("estimate", {}).get("per_kernel", []), indent=2
        )
    )


if __name__ == "__main__":
    main()
