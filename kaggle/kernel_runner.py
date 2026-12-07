"""Kaggle kernel entry point (template). ``build.py`` copies this file into each kernel as ``kernel.py`` with
``SPEC_JSON`` filled in; the rest is identical in every kernel.

Runs with the Kaggle image's own Python and the standard library only:

1. find the bundle dataset (``bundle.json``) under /kaggle/input, extracting archives if Kaggle kept them;
2. install uv, make sure a CPython 3.12 exists (``uv python install 3.12`` when the image's Python differs),
   create a virtual environment outside /kaggle/working;
3. install the hash-pinned requirements exported from uv.lock with ``--no-deps`` (the export is the full
   closure), then the stockwright wheel; the GPU kernel first installs the pinned torch from the PyTorch CUDA
   index that matches the driver, falling back to PyPI, and records which device torch can use;
4. forecast kernels: download UCI Online Retail II with ``experiments/fetch_data.py`` (SHA-256 pinned),
   download pinned foundation-model weights when needed, run ``prepare`` and ``forecasts``;
   analysis kernel: merge the forecast kernels' outputs (kernel sources) and run the analysis stages;
5. write everything to /kaggle/working/runs/<run_id>/ plus ``kernels/<kernel>.json`` with step timings.

``merge_run_tree`` is also used by ``kaggle/pull.py`` to merge downloaded kernel outputs locally.
"""

from __future__ import annotations

import hashlib
import json
import os
import platform
import shutil
import subprocess
import sys
import tempfile
import time
import zipfile
from pathlib import Path
from typing import Any

SPEC_JSON = "{}"

INPUT_ROOT = Path("/kaggle/input")
WORKING = Path("/kaggle/working")
SCRATCH = Path(tempfile.gettempdir()) / "stockwright"
TORCH_PREFIXES = ("torch", "triton", "nvidia-", "cuda-")


def log(message: str) -> None:
    print(f"[{time.strftime('%H:%M:%S')}] {message}", flush=True)


def sha256_file(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def run(argv: list[str], *, cwd: Path | None = None, env: dict[str, str] | None = None) -> None:
    log("$ " + " ".join(argv))
    subprocess.run(argv, cwd=cwd, env=env, check=True)  # noqa: S603 - argv lists built from the spec


# --------------------------------------------------------------------------------------------- merging


def _same_run(relative: Path, a: Path, b: Path) -> bool:
    if relative.as_posix() != "run.json":
        return False
    first, second = json.loads(a.read_text()), json.loads(b.read_text())
    return bool(first.get("config_hash")) and first.get("config_hash") == second.get("config_hash")


def merge_run_tree(source: Path, target: Path, origin: str) -> list[dict[str, str]]:
    """Copy one kernel's run directory into ``target``; return the conflicts found.

    Files that already exist with identical content are skipped. A stage record (``stages/*.json``) that
    collides is kept under a name suffixed with the origin, so every invocation's record survives.
    ``manifest.json`` is skipped (it is rebuilt after merging), and ``run.json`` files that differ only in
    their creation time (same config hash) are treated as identical. Any other file that exists with different
    content keeps the first copy and is reported as a conflict.
    """
    conflicts: list[dict[str, str]] = []
    for path in sorted(p for p in source.rglob("*") if p.is_file()):
        relative = path.relative_to(source)
        if relative.as_posix() == "manifest.json":
            continue
        destination = target / relative
        if destination.exists():
            if sha256_file(destination) == sha256_file(path) or _same_run(relative, destination, path):
                continue
            if relative.parts[0] == "stages":
                destination = destination.with_name(f"{destination.stem}--from-{origin}.json")
            else:
                conflicts.append({"file": relative.as_posix(), "kept": "first", "ignored_from": origin})
                continue
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(path, destination)
    return conflicts


# ----------------------------------------------------------------------------------------------- bundle


def find_bundle(root: Path = INPUT_ROOT) -> Path:
    """Directory holding bundle.json; archives Kaggle did not unpack are extracted into scratch space."""
    for marker in sorted(root.rglob("bundle.json")):
        return marker.parent
    extract = SCRATCH / "bundle"
    for archive in sorted(root.rglob("*")):
        if archive.suffix == ".zip" and zipfile.is_zipfile(archive):
            with zipfile.ZipFile(archive) as zf:
                if any(name.endswith("bundle.json") for name in zf.namelist()):
                    zf.extractall(extract)
    for marker in sorted(extract.rglob("bundle.json")):
        return marker.parent
    raise SystemExit("bundle.json not found under /kaggle/input; attach the bundle dataset to this kernel")


def locate(bundle: Path, relative: str) -> Path:
    """A bundle path, also when Kaggle unpacked a directory one level deeper or kept it as an archive."""
    direct = bundle / relative
    if direct.exists():
        return direct
    for candidate in sorted(bundle.rglob(Path(relative).name)):
        if candidate.as_posix().endswith(relative):
            return candidate
    archive = bundle / f"{relative.split('/', maxsplit=1)[0]}.zip"
    if archive.exists():
        target = SCRATCH / "unpacked"
        with zipfile.ZipFile(archive) as zf:
            zf.extractall(target)
        for candidate in sorted(target.rglob(Path(relative).name)):
            if candidate.as_posix().endswith(relative):
                return candidate
    raise SystemExit(f"{relative} is missing from the bundle")


def verify_bundle(bundle: Path, manifest: dict[str, Any]) -> None:
    for relative, digest in manifest["files"].items():
        if sha256_file(locate(bundle, relative)) != digest:
            raise SystemExit(f"bundle file {relative} does not match its recorded SHA-256")


# ---------------------------------------------------------------------------------------- environment


def ensure_uv(version: str) -> str:
    run([sys.executable, "-m", "pip", "install", "--quiet", "--disable-pip-version-check", f"uv=={version}"])
    found = shutil.which("uv")
    if found:
        return found
    candidate = Path(sys.executable).with_name("uv")
    if candidate.exists():
        return str(candidate)
    raise SystemExit("uv was installed but is not on PATH")


def make_venv(uv: str, python: str) -> Path:
    if f"{sys.version_info.major}.{sys.version_info.minor}" != python:
        run([uv, "python", "install", python])
    venv = SCRATCH / "venv"
    run([uv, "venv", "--python", python, str(venv)])
    return venv / "bin" / "python"


def driver_major() -> int | None:
    smi = shutil.which("nvidia-smi")
    if smi is None:
        return None
    out = subprocess.run(  # noqa: S603 - fixed argv
        [smi, "--query-gpu=driver_version", "--format=csv,noheader"],
        capture_output=True,
        text=True,
        check=False,
    )
    try:
        return int(out.stdout.strip().splitlines()[0].split(".")[0])
    except (IndexError, ValueError):
        return None


def torch_indexes(driver: int | None, indexes: list[list[Any]]) -> list[str]:
    """PyTorch CUDA indexes usable with the driver, newest first (``indexes``: [url, minimum driver])."""
    if driver is None:
        return []
    return [url for url, minimum in indexes if driver >= int(minimum)]


def install_torch(uv: str, python: Path, spec: dict[str, Any], status: dict[str, Any]) -> None:
    torch_spec = spec["torch"]
    driver = driver_major()
    status["gpu_driver_major"] = driver
    for index in torch_indexes(driver, torch_spec["indexes"]):
        try:
            run(
                [
                    uv,
                    "pip",
                    "install",
                    "--python",
                    str(python),
                    f"torch=={torch_spec['version']}",
                    "--index-url",
                    index,
                ]
            )
            status["torch_index"] = index
            break
        except subprocess.CalledProcessError:
            log(f"torch {torch_spec['version']} is not installable from {index}; trying the next index")
    else:
        run([uv, "pip", "install", "--python", str(python), f"torch=={torch_spec['version']}"])
        status["torch_index"] = "pypi"
    probe = subprocess.run(  # noqa: S603 - fixed argv
        [str(python), "-c", "import torch; print(torch.__version__, torch.cuda.is_available())"],
        capture_output=True,
        text=True,
        check=False,
    )
    status["torch_probe"] = probe.stdout.strip() or probe.stderr.strip()[-500:]
    log(f"torch: {status['torch_probe']}")


def install(
    uv: str,
    python: Path,
    bundle: Path,
    *,
    manifest: dict[str, Any],
    spec: dict[str, Any],
    status: dict[str, Any],
) -> None:
    if spec["gpu"]:
        install_torch(uv, python, spec, status)
    requirements = locate(bundle, manifest["requirements"]["gpu" if spec["gpu"] else "cpu"])
    run(
        [
            uv,
            "pip",
            "install",
            "--python",
            str(python),
            "--no-deps",
            "--require-hashes",
            "-r",
            str(requirements),
        ]
    )
    package = manifest["package"]
    path = locate(bundle, package["path"])
    if package["kind"] == "wheel":
        run([uv, "pip", "install", "--python", str(python), "--no-deps", str(path)])
    else:
        source = SCRATCH / "source"
        with zipfile.ZipFile(path) as zf:
            zf.extractall(source)
        run([uv, "pip", "install", "--python", str(python), "--no-deps", str(source)])


# ------------------------------------------------------------------------------------------------ stages


def pipeline_env(code: Path, manifest: dict[str, Any], kernel: str) -> dict[str, str]:
    env = dict(os.environ)
    env.update(
        {
            "PYTHONPATH": str(code),
            "PYTHONDONTWRITEBYTECODE": "1",
            "MPLBACKEND": "Agg",
            "STOCKWRIGHT_GIT_COMMIT": str(manifest.get("git_commit") or ""),
            "STOCKWRIGHT_GIT_DIRTY": "1" if manifest.get("git_dirty") else "0",
            "STOCKWRIGHT_KAGGLE_KERNEL": kernel,
        }
    )
    return env


def merge_sources(run_id: str, runs: Path, status: dict[str, Any]) -> None:
    target = runs / run_id
    conflicts: list[dict[str, str]] = []
    merged = []
    sources = [
        p for depth in ("*", "*/*", "*/*/*") for p in sorted(INPUT_ROOT.glob(f"{depth}/runs/{run_id}"))
    ]
    for source in sources:
        origin = source.parents[1].name
        conflicts += merge_run_tree(source, target, origin)
        merged.append(origin)
    if not merged:
        raise SystemExit(f"no kernel source holds runs/{run_id}; attach the forecast kernels' outputs")
    status["merged_sources"] = merged
    status["merge_conflicts"] = conflicts
    for conflict in conflicts:
        log(f"merge conflict kept first copy: {conflict}")


class Kernel:
    """State of one kernel run: its spec, the status document and step timing."""

    def __init__(self, spec: dict[str, Any]) -> None:
        self.spec = spec
        self.run_id: str = spec["run_id"]
        self.name: str = spec["kernel"]
        self.runs = WORKING / "runs"
        self.status: dict[str, Any] = {
            "kernel": self.name,
            "run_id": self.run_id,
            "image_python": platform.python_version(),
            "cpu_count": os.cpu_count(),
            "steps": {},
            "status": "running",
        }
        self.status_path = self.runs / self.run_id / "kernels" / f"{self.name}.json"
        self._last = time.perf_counter()

    def step(self, name: str) -> None:
        now = time.perf_counter()
        self.status["steps"][name] = round(now - self._last, 1)
        self._last = now
        self.status_path.parent.mkdir(parents=True, exist_ok=True)
        self.status_path.write_text(json.dumps(self.status, indent=2))

    def pipeline(self, python: Path, code: Path) -> tuple[list[str], list[str]]:
        command = [str(python), "-m", "experiments.run"]
        args = [
            "--run-id",
            self.run_id,
            "--config",
            str(code / self.spec["config"]),
            "--runs-dir",
            str(self.runs),
        ]
        return command, args + [f"--set={o}" for o in self.spec.get("overrides", [])]


def run_analysis(kernel: Kernel, python: Path, code: Path, env: dict[str, str]) -> None:
    merge_sources(kernel.run_id, kernel.runs, kernel.status)
    kernel.step("merge_sources")
    command, args = kernel.pipeline(python, code)
    for stage in kernel.spec["stages"]:
        run([*command, stage, *args], cwd=code, env=env)
        kernel.step(stage)


def run_forecast_kernel(kernel: Kernel, python: Path, code: Path, env: dict[str, str]) -> None:
    spec = kernel.spec
    data = SCRATCH / "data"
    parquet = data / "online_retail_ii.parquet"
    fetch = ["-m", "experiments.fetch_data", "--raw-dir", str(data / "raw"), "--out", str(parquet)]
    run([str(python), *fetch], cwd=code, env=env)
    kernel.step("fetch_data")
    forecast_args = ["--models", ",".join(spec["models"])]
    if spec.get("tenants"):
        forecast_args += ["--tenants", ",".join(spec["tenants"])]
    if spec["gpu"]:
        weights = SCRATCH / "hf"
        config = str(code / spec["config"])
        models = ",".join(spec["models"])
        weights_cmd = [
            "-m",
            "experiments.fetch_weights",
            "--config",
            config,
            "--dest",
            str(weights),
            "--models",
            models,
        ]
        run([str(python), *weights_cmd], cwd=code, env=env)
        kernel.step("fetch_weights")
        forecast_args += ["--with-chronos", "--device", "auto", "--weights-dir", str(weights)]
    command, args = kernel.pipeline(python, code)
    run([*command, "prepare", *args, "--input", str(parquet)], cwd=code, env=env)
    kernel.step("prepare")
    run([*command, "forecasts", *args, *forecast_args], cwd=code, env=env)
    kernel.step("forecasts")


def main() -> None:
    spec: dict[str, Any] = json.loads(SPEC_JSON)
    if not spec:
        raise SystemExit("this is the kernel template; build.py writes the runnable kernels")
    kernel = Kernel(spec)
    try:
        SCRATCH.mkdir(parents=True, exist_ok=True)
        bundle = find_bundle()
        manifest: dict[str, Any] = json.loads((bundle / "bundle.json").read_text())
        verify_bundle(bundle, manifest)
        kernel.status["git_commit"] = manifest.get("git_commit")
        kernel.step("locate_bundle")
        uv = ensure_uv(spec["uv_version"])
        python = make_venv(uv, spec["python"])
        install(uv, python, bundle, manifest=manifest, spec=spec, status=kernel.status)
        kernel.step("install")
        code = locate(bundle, "code/experiments/run.py").parent.parent
        env = pipeline_env(code, manifest, kernel.name)
        if spec["analysis"]:
            run_analysis(kernel, python, code, env)
        else:
            run_forecast_kernel(kernel, python, code, env)
        kernel.status["status"] = "complete"
    except BaseException as exc:
        kernel.status["status"] = "failed"
        kernel.status["error"] = f"{type(exc).__name__}: {exc}"
        raise
    finally:
        kernel.step("finish")
        shutil.rmtree(SCRATCH / "data", ignore_errors=True)


if __name__ == "__main__":
    main()
