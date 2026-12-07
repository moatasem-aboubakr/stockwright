"""Shared benchmark plumbing: environment capture, the machine-load gate, peak-RSS sampling, throwaway
databases bootstrapped like production (``tests/db_support.py``), synthetic tenants and result files.

Every measurement records the 1/5/15-minute load average (``os.getloadavg``, the numbers ``uptime`` prints)
before and after it. Before a measurement starts, a 1-minute load above ``load_gate.max_load_1m`` makes the
gate wait ``wait_seconds`` and look again, up to ``retries`` times; if the machine is still busy the
measurement runs anyway and is marked ``noisy``.
"""

from __future__ import annotations

import base64
import contextlib
import gzip
import json
import os
import platform
import secrets
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import psutil
import psycopg
from pydantic import SecretStr

REPO = Path(__file__).resolve().parents[1]
CONFIG_PATH = REPO / "benchmarks" / "config.json"
RESULTS_ROOT = REPO / "benchmarks" / "results"
if str(REPO / "tests") not in sys.path:
    sys.path.insert(0, str(REPO / "tests"))

from db_support import TestDatabase, bootstrap_database, drop_database  # noqa: E402
from stockwright.app.config import Settings  # noqa: E402
from stockwright.app.context import Platform  # noqa: E402
from stockwright.app.db import utcnow  # noqa: E402
from stockwright.app.models import UploadKind, User  # noqa: E402
from stockwright.app.services import uploads  # noqa: E402
from stockwright.app.services.audit import Actor  # noqa: E402
from stockwright.app.services.orgs import create_org  # noqa: E402
from stockwright.ml.constants import week_floor  # noqa: E402


def log(message: str) -> None:
    print(f"[bench {datetime.now(UTC):%H:%M:%S}] {message}", file=sys.stderr, flush=True)


def load_config() -> dict[str, Any]:
    config: dict[str, Any] = json.loads(CONFIG_PATH.read_text())
    config["admin_url"] = os.environ.get("STOCKWRIGHT_BENCH_ADMIN_URL", config["admin_url"])
    return config


# --- environment ------------------------------------------------------------------------------------------


def _command(args: list[str]) -> str | None:
    try:
        result = subprocess.run(args, capture_output=True, text=True, check=False, timeout=20)  # noqa: S603
    except (OSError, subprocess.TimeoutExpired):
        return None
    return result.stdout.strip() if result.returncode == 0 else None


def environment(config: dict[str, Any]) -> dict[str, Any]:
    """Hardware, OS, Python and PostgreSQL versions and the PostgreSQL container's resource caps."""
    info: dict[str, Any] = {
        "captured_at": datetime.now(UTC).isoformat(timespec="seconds"),
        "python": sys.version.split()[0],
        "platform": platform.platform(),
        "uptime": _command(["uptime"]),
    }
    if sys.platform == "darwin":
        info["hw_model"] = _command(["sysctl", "-n", "hw.model"])
        info["cpu"] = _command(["sysctl", "-n", "machdep.cpu.brand_string"])
        ncpu = _command(["sysctl", "-n", "hw.ncpu"])
        memsize = _command(["sysctl", "-n", "hw.memsize"])
        info["hw_ncpu"] = int(ncpu) if ncpu else None
        info["hw_memsize_bytes"] = int(memsize) if memsize else None
        info["os"] = " ".join(
            filter(None, [_command(["sw_vers", "-productName"]), _command(["sw_vers", "-productVersion"])])
        )
    else:
        info["hw_ncpu"] = os.cpu_count()
        info["os"] = platform.platform()
    with psycopg.connect(config["admin_url"], connect_timeout=5) as conn:
        settings = {}
        for name in ("server_version", "shared_buffers", "work_mem", "max_connections"):
            row = conn.execute(f"SHOW {name}").fetchone()  # fixed names, no user input
            settings[name] = row[0] if row else None
        info["postgres"] = settings
    container = config.get("postgres_container") or {}
    docker = shutil.which("docker")
    if docker and container:
        caps = _command(
            [
                docker,
                "--context",
                container["docker_context"],
                "inspect",
                container["name"],
                "--format",
                "{{.HostConfig.NanoCpus}} {{.HostConfig.Memory}} {{.Config.Image}}",
            ]
        )
        if caps:
            nano, memory, image = caps.split()
            info["postgres_container"] = {
                "cpus": int(nano) / 1e9,
                "memory_bytes": int(memory),
                "image": image,
                "docker_context": container["docker_context"],
            }
    return info


# --- load gate and measurements ---------------------------------------------------------------------------


def loadavg() -> list[float]:
    return [round(value, 2) for value in os.getloadavg()]


def wait_for_quiet(gate: dict[str, Any]) -> dict[str, Any]:
    """Wait (up to ``retries`` times ``wait_seconds``) while the 1-minute load exceeds ``max_load_1m``."""
    waits = 0
    load = loadavg()
    while load[0] > gate["max_load_1m"] and waits < gate["retries"]:
        log(f"1-minute load {load[0]} > {gate['max_load_1m']}; waiting {gate['wait_seconds']} s")
        time.sleep(gate["wait_seconds"])
        waits += 1
        load = loadavg()
    return {"load_before": load, "load_waits": waits, "noisy": load[0] > gate["max_load_1m"]}


class RssSampler:
    """Peak resident set size of this process while the block runs (sampled every ``interval`` s)."""

    def __init__(self, interval: float = 0.005) -> None:
        self.interval = interval
        self.process = psutil.Process()
        self.start_rss = 0
        self.peak_rss = 0
        self._stop = threading.Event()
        self._thread = threading.Thread(target=self._run, daemon=True)

    def _run(self) -> None:
        while not self._stop.is_set():
            self.peak_rss = max(self.peak_rss, self.process.memory_info().rss)
            self._stop.wait(self.interval)

    def __enter__(self) -> RssSampler:
        self.start_rss = self.peak_rss = self.process.memory_info().rss
        self._thread.start()
        return self

    def __exit__(self, *exc: object) -> None:
        self._stop.set()
        self._thread.join()
        self.peak_rss = max(self.peak_rss, self.process.memory_info().rss)


def command_line() -> str:
    """The command as run from the repository root (``python -m benchmarks.<name> ...``), without the
    machine's absolute paths."""
    script = Path(sys.argv[0]).resolve()
    if script.is_relative_to(REPO) and script.suffix == ".py":
        module = ".".join(script.relative_to(REPO).with_suffix("").parts)
        return " ".join(["python", "-m", module, *sys.argv[1:]])
    return " ".join(["python", Path(sys.argv[0]).name, *sys.argv[1:]])


@dataclass
class Recorder:
    """Collects measurements for one benchmark script and writes them to ``results/<date>/<name>.json``."""

    name: str
    config: dict[str, Any]
    measurements: list[dict[str, Any]] = field(default_factory=list)
    notes: list[str] = field(default_factory=list)

    @contextlib.contextmanager
    def measure(self, step: str, *, sample_rss: bool = True, **params: Any) -> Iterator[dict[str, Any]]:
        """Time the block; with ``sample_rss`` a thread samples this process's RSS every 5 ms meanwhile.
        Steps made of many short database round trips are timed without it (``sample_rss=False``): the
        sampling thread competes for the GIL and adds milliseconds to each round trip."""
        record: dict[str, Any] = {"step": step, "params": params}
        record |= wait_for_quiet(self.config["load_gate"])
        sampler = RssSampler() if sample_rss else None
        started = time.perf_counter()
        with sampler or contextlib.nullcontext():
            yield record
        record["wall_s"] = round(time.perf_counter() - started, 4)
        if sampler is not None:
            record["rss_start_mb"] = round(sampler.start_rss / 2**20, 1)
            record["rss_peak_mb"] = round(sampler.peak_rss / 2**20, 1)
            record["rss_growth_mb"] = round((sampler.peak_rss - sampler.start_rss) / 2**20, 1)
        record["load_after"] = loadavg()
        self.measurements.append(record)
        log(
            f"{step} {params}: {record['wall_s']:.3f} s, peak RSS +{record.get('rss_growth_mb', '-')} MB "
            f"(load {record['load_before'][0]} -> {record['load_after'][0]})"
        )

    def write(self, extra: dict[str, Any] | None = None, *, label: str | None = None) -> Path:
        day = os.environ.get("STOCKWRIGHT_BENCH_DATE") or datetime.now(UTC).date().isoformat()
        directory = RESULTS_ROOT / day
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"{self.name}{'-' + label if label else ''}.json"
        payload = {
            "benchmark": self.name,
            "label": label,
            "command": command_line(),
            "environment": environment(self.config),
            "measurements": self.measurements,
            "notes": self.notes,
            **(extra or {}),
        }
        path.write_text(json.dumps(payload, indent=2, default=str) + "\n")
        # STOCKWRIGHT_BENCH_DATE may name a directory outside the repository (an absolute path).
        log(f"wrote {path.relative_to(REPO) if path.is_relative_to(REPO) else path}")
        return path


# --- throwaway database and settings ----------------------------------------------------------------------


@contextlib.contextmanager
def throwaway_database(config: dict[str, Any], prefix: str = "sw_bench") -> Iterator[TestDatabase]:
    """A new database bootstrapped like production; always dropped on exit."""
    name = f"{prefix}_{secrets.token_hex(4)}"
    log(f"creating database {name}")
    try:
        yield bootstrap_database(config["admin_url"], name)
    finally:
        drop_database(config["admin_url"], name)
        log(f"dropped database {name}")


@contextlib.contextmanager
def workdir(prefix: str = "stockwright-bench-") -> Iterator[Path]:
    path = Path(tempfile.mkdtemp(prefix=prefix))
    try:
        yield path
    finally:
        shutil.rmtree(path, ignore_errors=True)


def app_env(database: TestDatabase, directory: Path, origin: str, **extra: str) -> dict[str, str]:
    """STOCKWRIGHT_* settings shared by the processes of one benchmark stack (production defaults else)."""
    env = {
        "STOCKWRIGHT_ENVIRONMENT": "development",
        "STOCKWRIGHT_DATABASE_URL": database.app_sqlalchemy_url,
        "STOCKWRIGHT_APP_ORIGIN": origin,
        "STOCKWRIGHT_SECRET_ENCRYPTION_KEY": base64.b64encode(secrets.token_bytes(32)).decode(),
        "STOCKWRIGHT_EMAIL_BACKEND": "file",
        "STOCKWRIGHT_EMAIL_OUTBOX_DIR": str(directory / "outbox"),
        "STOCKWRIGHT_ARTIFACT_DIR": str(directory / "artifacts"),
        "STOCKWRIGHT_LOG_LEVEL": "WARNING",
        "STOCKWRIGHT_MAX_UPLOAD_BYTES": str(100 * 2**20),
    }
    env.update(extra)
    return env


def settings_from_env(env: dict[str, str]) -> Settings:
    """Settings as a process started with ``env`` would read them (other STOCKWRIGHT_* variables ignored)."""
    saved = {key: value for key, value in os.environ.items() if key.startswith("STOCKWRIGHT_")}
    try:
        for key in saved:
            del os.environ[key]
        os.environ.update(env)
        return Settings()
    finally:
        for key in env:
            os.environ.pop(key, None)
        os.environ.update(saved)


def build_platform(settings: Settings) -> Platform:
    return Platform.build(settings)


def secret(value: str) -> SecretStr:
    return SecretStr(value)


# --- synthetic tenants --------------------------------------------------------------------------------------


def last_complete_week(now: datetime | None = None) -> pd.Timestamp:
    """The Monday starting the last complete week before ``now`` (the panel's last week)."""
    moment = pd.Timestamp(now or utcnow()).tz_convert(None)
    current = pd.Timestamp(week_floor(pd.DatetimeIndex([moment]))[0])
    return current - pd.Timedelta(weeks=1)


def synthetic_lines(
    n_lines: int,
    n_skus: int,
    weeks: int,
    *,
    end_week: pd.Timestamp,
    seed: int = 11,
    guest_share: float = 0.2,
) -> pd.DataFrame:
    """``n_lines`` order lines over ``weeks`` weeks ending with ``end_week`` for ``n_skus`` SKUs.

    Each SKU has a log-normal popularity and a random-walk level (no yearly seasonality, so the naive
    forecast beats seasonal naive), lines are spread over the week, about four lines share an order id and
    a timestamp and a customer id (blank for ``guest_share`` of the orders, so stored customer references
    mix values and NULLs), quantities are geometric (mean about 3) and prices fixed per SKU with a little
    noise.
    """
    rng = np.random.default_rng(seed)
    popularity = rng.lognormal(0.0, 1.0, n_skus)
    level = np.exp(np.cumsum(rng.normal(0.0, 0.08, (n_skus, weeks)), axis=1))
    intensity = (popularity[:, None] * level).ravel()
    counts = rng.multinomial(n_lines, intensity / intensity.sum())
    cell = np.repeat(np.arange(n_skus * weeks), counts)
    sku_index, week_index = np.divmod(cell, weeks)
    start = end_week - pd.Timedelta(weeks=weeks - 1)
    seconds = rng.integers(8 * 3600, 20 * 3600, cell.size) + 86_400 * rng.integers(0, 7, cell.size)
    stamps = (
        start.to_datetime64().astype("datetime64[s]")
        + week_index.astype("timedelta64[W]").astype("timedelta64[s]")
        + seconds.astype("timedelta64[s]")
    ).astype("datetime64[s]")
    order = np.argsort(stamps, kind="stable")
    stamps, sku_index = stamps[order], sku_index[order]
    order_number = np.arange(cell.size) // 4
    first_of_order = np.minimum.reduceat(stamps.astype(np.int64), np.arange(0, cell.size, 4))
    stamps = first_of_order[order_number].astype("datetime64[s]")
    base_price = np.round(rng.lognormal(1.5, 0.6, n_skus), 2) + 0.5
    price = np.round(base_price[sku_index] * rng.uniform(0.97, 1.03, cell.size), 2)
    n_orders = int(order_number[-1]) + 1 if cell.size else 0
    customers = np.array([f"C{k:05d}" for k in rng.integers(0, 5_000, n_orders)], dtype=object)
    customers[rng.random(n_orders) < guest_share] = ""
    return pd.DataFrame(
        {
            "order_id": [f"SO{k:08d}" for k in order_number],
            "sku": [f"P{k:06d}" for k in sku_index],
            "ordered_at": pd.DatetimeIndex(stamps).strftime("%Y-%m-%dT%H:%M:%S"),
            "quantity": rng.geometric(0.35, cell.size),
            "unit_price": price,
            "customer_id": customers[order_number],
        }
    )


def csv_gz(frame: pd.DataFrame) -> bytes:
    return gzip.compress(frame.to_csv(index=False, lineterminator="\n").encode(), compresslevel=6, mtime=0)


def inventory_bytes(skus: list[str], as_of: pd.Timestamp, on_hand: float = 0.0) -> bytes:
    frame = pd.DataFrame({"sku": skus, "as_of": as_of.date().isoformat(), "on_hand": on_hand, "on_order": 0})
    return frame.to_csv(index=False, lineterminator="\n").encode()


@dataclass(frozen=True)
class Tenant:
    user_id: uuid.UUID
    org_id: uuid.UUID
    email: str
    password: str


def create_tenant(
    platform_: Platform, database: TestDatabase, *, org_name: str, plan: str = "business", email: str = ""
) -> Tenant:
    """A verified owner (random password) and an organisation on ``plan``."""
    address = email or f"bench-{secrets.token_hex(4)}@example.com"
    password = secrets.token_urlsafe(18)
    with platform_.database.transaction() as db:
        user = User(
            email=address,
            password_hash=platform_.passwords.hash(password),
            display_name="Benchmark owner",
            email_verified_at=utcnow(),
        )
        db.add(user)
        db.flush()
        org = create_org(db, user, org_name, actor=Actor(user_id=user.id))
        user_id, org_id = user.id, org.id
    with psycopg.connect(database.owner_url, autocommit=True) as conn:
        conn.execute("UPDATE organizations SET plan = %s WHERE id = %s", (plan, org_id))
        conn.execute("UPDATE subscriptions SET plan = %s WHERE org_id = %s", (plan, org_id))
    return Tenant(user_id=user_id, org_id=org_id, email=address, password=password)


def register(platform_: Platform, tenant: Tenant, kind: UploadKind, data: bytes, filename: str) -> uuid.UUID:
    """Store an upload and create its row, as the upload API does, without enqueueing the ingest job."""
    with platform_.database.transaction() as db:
        upload, _ = uploads.register_upload(
            db,
            platform_.settings,
            tenant.org_id,
            kind=kind,
            filename=filename,
            data=data,
            created_by=tenant.user_id,
            actor=Actor(user_id=tenant.user_id),
            via="benchmark",
            enqueue_ingest=False,
        )
        return upload.id


def ingest(
    platform_: Platform, tenant: Tenant, kind: UploadKind, data: bytes, filename: str
) -> dict[str, Any]:
    upload_id = register(platform_, tenant, kind, data, filename)
    return uploads.ingest_upload(
        platform_.database, platform_.settings, tenant.org_id, upload_id, now=utcnow()
    )


def write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(payload, indent=2, default=str) + "\n")
