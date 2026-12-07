"""API latency benchmark: one ``stockwright api`` process (1 uvicorn worker, as one production container)
against a seeded throwaway database, measured with ``benchmarks/load.py``.

Setup (timed, recorded as ``setup_*`` steps): the demo tenant (``stockwright seed-demo``: bundled sample,
backtest, gate, forecast, proposal) and a synthetic 1,000-SKU tenant (``api.catalogue_lines`` order lines over
104 weeks, product descriptions, backtest with ``api.families``, promotion, forecast, inventory and one draft
proposal). The read endpoints are measured against the synthetic tenant, signed in as its owner.

For each endpoint and each concurrency level: ``warmup_requests`` unmeasured requests, then
``requests_per_level`` (or the endpoint's override) measured ones. Sign-in (argon2id with the production
RFC 9106 low-memory parameters) is measured separately with ``login_requests`` per level, and proposal
creation (``POST /order-proposals``, computed inside the request) sequentially. The API process's peak RSS is
sampled during every level. Rate limits on sign-in are raised for the run (it would otherwise answer 429 after
30 attempts from one address); every other setting keeps its production default.

Usage: ``python -m benchmarks.api_latency [--requests N] [--only name,name]``
"""

from __future__ import annotations

import argparse
import asyncio
import contextlib
import json
import os
import signal
import subprocess
import sys
import threading
import time
import urllib.error
import urllib.request
import uuid
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import pandas as pd
import psutil

from benchmarks.common import (
    REPO,
    Recorder,
    Tenant,
    app_env,
    build_platform,
    create_tenant,
    csv_gz,
    ingest,
    inventory_bytes,
    last_complete_week,
    load_config,
    loadavg,
    log,
    settings_from_env,
    synthetic_lines,
    throwaway_database,
    wait_for_quiet,
    workdir,
)
from benchmarks.load import RequestFn, client_for, run_level
from benchmarks.scale import prepare_forecast
from stockwright.app.db import utcnow
from stockwright.app.models import UploadKind
from stockwright.app.services import orders, uploads
from stockwright.app.services.audit import Actor

DEMO_EMAIL = "bench.demo@example.com"
OPEN_LIMIT = json.dumps({"capacity": 100_000, "refill_per_second": 1_000})


def _stockwright() -> str:
    return str(Path(sys.executable).parent / "stockwright")


def seed_demo(env: dict[str, str], password: str) -> dict[str, Any]:
    result = subprocess.run(  # noqa: S603 - fixed argument list
        [_stockwright(), "seed-demo", "--email", DEMO_EMAIL, "--password-stdin"],
        input=(password + "\n").encode(),
        env={**{k: v for k, v in os.environ.items() if not k.startswith("STOCKWRIGHT_")}, **env},
        cwd=REPO,
        capture_output=True,
        check=False,
    )
    if result.returncode != 0:
        raise RuntimeError(f"seed-demo failed: {result.stderr.decode(errors='replace')[-2000:]}")
    summary: dict[str, Any] = json.loads(result.stdout)
    return summary


def seed_catalogue(
    recorder: Recorder, platform: Any, database: Any, config: dict[str, Any]
) -> dict[str, Any]:
    api = config["api"]
    n_skus, n_lines = api["catalogue_skus"], api["catalogue_lines"]
    end_week = last_complete_week()
    lines = synthetic_lines(n_lines, n_skus, 104, end_week=end_week, seed=23)
    skus = sorted(lines["sku"].unique())
    tenant = create_tenant(platform, database, org_name="Catalogue 1000")
    colours = ["red", "blue", "green", "oak", "linen", "slate", "amber", "ivory"]
    products = pd.DataFrame(
        {
            "sku": skus,
            "description": [f"{colours[k % 8]} item {k}" for k in range(len(skus))],
            "lead_time_mean_weeks": 2,
            "moq": 1,
            "case_pack": [1 + (k % 3) * 5 for k in range(len(skus))],
        }
    )
    ingest(platform, tenant, UploadKind.PRODUCTS, products.to_csv(index=False).encode(), "products.csv")
    with recorder.measure("setup_ingest_catalogue", lines=n_lines, skus=n_skus) as record:
        record["result"] = ingest(platform, tenant, UploadKind.ORDERS, csv_gz(lines), "orders.csv.gz")
        record["result"]["demand"] = uploads.rebuild_demand(platform.database, tenant.org_id, now=utcnow())
    params = {"lines": n_lines, "skus": n_skus}
    run_id = prepare_forecast(recorder, platform, tenant, api["families"], params)
    ingest(platform, tenant, UploadKind.INVENTORY, inventory_bytes(skus, end_week), "stock.csv")
    with platform.database.transaction() as db:
        proposal = orders.build_proposal(
            db,
            platform.settings,
            tenant.org_id,
            run_id=run_id,
            created_by=tenant.user_id,
            actor=Actor(user_id=tenant.user_id),
            now=utcnow(),
        )
        proposal_id = proposal.id
    return {"tenant": tenant, "skus": skus, "proposal_id": proposal_id, "run_id": run_id}


class ApiProcess:
    def __init__(self, env: dict[str, str], port: int, logs: Path) -> None:
        self.port = port
        self.log = logs.open("ab")
        self.process = subprocess.Popen(  # noqa: S603 - fixed argument list
            [_stockwright(), "api", "--host", "127.0.0.1", "--port", str(port), "--workers", "1"],
            env={**{k: v for k, v in os.environ.items() if not k.startswith("STOCKWRIGHT_")}, **env},
            cwd=REPO,
            stdout=self.log,
            stderr=subprocess.STDOUT,
            start_new_session=True,
        )

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def wait_ready(self, timeout: float = 60.0) -> None:
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            if self.process.poll() is not None:
                raise RuntimeError(f"the API exited early with code {self.process.returncode}")
            try:
                with urllib.request.urlopen(f"{self.base_url}/api/v1/readyz", timeout=2) as response:  # noqa: S310
                    if response.status == 200:
                        return
            except (urllib.error.URLError, ConnectionError, TimeoutError):
                pass
            time.sleep(0.3)
        raise RuntimeError("the API did not become ready")

    def stop(self) -> None:
        if self.process.poll() is None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(self.process.pid, signal.SIGTERM)
            try:
                self.process.wait(timeout=15)
            except subprocess.TimeoutExpired:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(self.process.pid, signal.SIGKILL)
                self.process.wait(timeout=5)
        self.log.close()
        log(f"stopped the API (exit {self.process.returncode})")


@contextlib.contextmanager
def peak_rss(pid: int, interval: float = 0.02) -> Iterator[dict[str, float]]:
    """Peak RSS (MB) of process ``pid`` and its children while the block runs."""
    result = {"peak_mb": 0.0}
    stop = threading.Event()
    process = psutil.Process(pid)

    def sample() -> None:
        while not stop.is_set():
            with contextlib.suppress(psutil.Error):
                rss = process.memory_info().rss + sum(
                    c.memory_info().rss for c in process.children(recursive=True)
                )
                result["peak_mb"] = max(result["peak_mb"], rss / 2**20)
            stop.wait(interval)

    thread = threading.Thread(target=sample, daemon=True)
    thread.start()
    try:
        yield result
    finally:
        stop.set()
        thread.join()


async def signed_in(base_url: str, concurrency: int, origin: str, tenant: Tenant) -> httpx.AsyncClient:
    client = client_for(base_url, concurrency, headers={"Origin": origin})
    response = await client.post(
        "/api/v1/auth/login", json={"email": tenant.email, "password": tenant.password}
    )
    response.raise_for_status()
    client.headers["X-CSRF-Token"] = response.json()["csrf_token"]
    return client


def endpoints(
    org: uuid.UUID, skus: list[str], proposal_id: uuid.UUID
) -> dict[str, tuple[RequestFn, frozenset[int]]]:
    base = f"/api/v1/orgs/{org}"
    ok = frozenset({200})

    def get(path_for: Callable[[int], str]) -> RequestFn:
        async def request(client: httpx.AsyncClient, number: int) -> httpx.Response:
            return await client.get(path_for(number))

        return request

    return {
        "auth_me": (get(lambda n: "/api/v1/auth/me"), ok),
        "catalog_page": (get(lambda n: f"{base}/catalog?offset={(n * 50) % len(skus)}&limit=50"), ok),
        "catalog_search": (get(lambda n: f"{base}/catalog?q=item%20{n % 100}&limit=50"), ok),
        "catalog_sku": (get(lambda n: f"{base}/catalog/{skus[(n * 7919) % len(skus)]}"), ok),
        "forecasts_latest": (get(lambda n: f"{base}/forecasts/latest?limit=50"), ok),
        "proposal_detail": (get(lambda n: f"{base}/order-proposals/{proposal_id}"), ok),
        "monitoring": (get(lambda n: f"{base}/monitoring"), ok),
    }


async def measure_endpoints(
    recorder: Recorder,
    api: ApiProcess,
    config: dict[str, Any],
    tenant: Tenant,
    catalogue: dict[str, Any],
    *,
    requests_override: int | None,
    only: set[str] | None,
) -> None:
    settings = config["api"]
    origin = api.base_url
    table = endpoints(tenant.org_id, catalogue["skus"], catalogue["proposal_id"])
    for name, (request, expect) in table.items():
        if only and name not in only:
            continue
        count = requests_override or settings.get("requests_overrides", {}).get(
            name, settings["requests_per_level"]
        )
        for concurrency in settings["concurrency"]:
            client = await signed_in(origin, concurrency, origin, tenant)
            try:
                await run_level(
                    client,
                    request,
                    requests=settings["warmup_requests"],
                    concurrency=concurrency,
                    expect=expect,
                )
                gate = wait_for_quiet(config["load_gate"])
                with peak_rss(api.process.pid) as rss:
                    result = await run_level(
                        client, request, requests=count, concurrency=concurrency, expect=expect
                    )
            finally:
                await client.aclose()
            _record(recorder, name, concurrency, summary=result.summary(), gate=gate, peak=rss["peak_mb"])

    if not only or "login" in only:
        await _measure_login(recorder, api, config, tenant, requests_override)
    if not only or "create_proposal" in only:
        await _measure_create_proposal(recorder, api, config, tenant)


def _record(
    recorder: Recorder,
    name: str,
    concurrency: int,
    *,
    summary: dict[str, Any],
    gate: dict[str, Any],
    peak: float,
) -> None:
    record = {"step": name, "params": {"concurrency": concurrency}, **gate, **summary}
    record["api_peak_rss_mb"] = round(peak, 1)
    record["load_after"] = loadavg()
    recorder.measurements.append(record)
    log(
        f"{name} c={concurrency}: n={summary['n']} p50={summary['p50_ms']} p95={summary['p95_ms']} "
        f"p99={summary['p99_ms']} max={summary['max_ms']} ms, {summary['req_per_s']} req/s, "
        f"errors={summary['errors']} (load {gate['load_before'][0]} -> {record['load_after'][0]})"
    )


async def _measure_login(
    recorder: Recorder, api: ApiProcess, config: dict[str, Any], tenant: Tenant, override: int | None
) -> None:
    async def login(client: httpx.AsyncClient, number: int) -> httpx.Response:
        return await client.post(
            "/api/v1/auth/login", json={"email": tenant.email, "password": tenant.password}
        )

    for level, count in config["api"]["login_requests"].items():
        concurrency = int(level)
        client = client_for(api.base_url, concurrency, headers={"Origin": api.base_url})
        try:
            await run_level(client, login, requests=concurrency, concurrency=concurrency)
            gate = wait_for_quiet(config["load_gate"])
            with peak_rss(api.process.pid) as rss:
                result = await run_level(client, login, requests=override or count, concurrency=concurrency)
        finally:
            await client.aclose()
        _record(recorder, "login", concurrency, summary=result.summary(), gate=gate, peak=rss["peak_mb"])


async def _measure_create_proposal(
    recorder: Recorder, api: ApiProcess, config: dict[str, Any], tenant: Tenant
) -> None:
    async def create(client: httpx.AsyncClient, number: int) -> httpx.Response:
        return await client.post(f"/api/v1/orgs/{tenant.org_id}/order-proposals", json={})

    client = await signed_in(api.base_url, 1, api.base_url, tenant)
    try:
        await run_level(client, create, requests=1, concurrency=1, expect=frozenset({201}))
        gate = wait_for_quiet(config["load_gate"])
        with peak_rss(api.process.pid) as rss:
            result = await run_level(
                client,
                create,
                requests=config["api"]["create_proposal_requests"],
                concurrency=1,
                expect=frozenset({201}),
            )
    finally:
        await client.aclose()
    _record(recorder, "create_proposal", 1, summary=result.summary(), gate=gate, peak=rss["peak_mb"])


def main() -> int:
    parser = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    parser.add_argument("--requests", type=int, default=None, help="override every request count (trials)")
    parser.add_argument("--only", default=None, help="comma-separated endpoint names")
    parser.add_argument("--label", default=None)
    args = parser.parse_args()
    config = load_config()
    port = int(config["api"]["port"])
    recorder = Recorder("api_latency", config)
    only = set(args.only.split(",")) if args.only else None
    with throwaway_database(config) as database, workdir() as directory:
        origin = f"http://127.0.0.1:{port}"
        env = app_env(
            database,
            directory,
            origin,
            STOCKWRIGHT_RATE_LIMIT_LOGIN_IP=OPEN_LIMIT,
            STOCKWRIGHT_RATE_LIMIT_LOGIN_ACCOUNT=OPEN_LIMIT,
            STOCKWRIGHT_BACKTEST_FAMILIES=json.dumps(config["api"]["families"]),
        )
        settings = settings_from_env(env)
        platform = build_platform(settings)
        try:
            with recorder.measure("setup_seed_demo", families=config["api"]["families"]) as record:
                summary = seed_demo(env, f"Bench-{uuid.uuid4().hex}")
                record["result"] = {
                    "org_id": summary["org_id"],
                    "gate": (summary.get("pipeline") or {}).get("gate"),
                }
            catalogue = seed_catalogue(recorder, platform, database, config)
        finally:
            platform.database.dispose()
        api = ApiProcess(env, port, directory / "api.log")
        try:
            api.wait_ready()
            log(f"API ready on {api.base_url} (pid {api.process.pid})")
            asyncio.run(
                measure_endpoints(
                    recorder,
                    api,
                    config,
                    catalogue["tenant"],
                    catalogue,
                    requests_override=args.requests,
                    only=only,
                )
            )
        finally:
            api.stop()
    recorder.notes.append(
        "Sign-in rate limits raised for the run (STOCKWRIGHT_RATE_LIMIT_LOGIN_IP and _ACCOUNT); "
        "argon2id parameters are the production defaults."
    )
    recorder.write({"api": config["api"]}, label=args.label)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
