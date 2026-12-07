"""A small closed-loop HTTP load generator (asyncio + httpx), no external load tools.

``concurrency`` workers share one ``httpx.AsyncClient`` (at most ``concurrency`` connections) and take
request numbers from a shared counter until ``requests`` have been sent, each sending its next request as soon
as the previous one finished. Latency is measured per request from send to the end of the body
(``time.perf_counter``); throughput is completed requests over the wall time of the whole run. A response
with a status outside ``expect`` or a transport error counts as an error (its latency is still recorded).

Usage as a library: ``asyncio.run(run_level(client_factory, request, requests=500, concurrency=4))``.
"""

from __future__ import annotations

import asyncio
import math
import time
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

import httpx

RequestFn = Callable[[httpx.AsyncClient, int], Awaitable[httpx.Response]]


@dataclass(frozen=True)
class LevelResult:
    requests: int
    concurrency: int
    latencies_ms: list[float]
    errors: int
    statuses: dict[str, int]
    wall_s: float
    bytes_received: int

    def summary(self) -> dict[str, Any]:
        ordered = sorted(self.latencies_ms)
        return {
            "n": len(ordered),
            "concurrency": self.concurrency,
            "p50_ms": round(percentile(ordered, 50), 2),
            "p95_ms": round(percentile(ordered, 95), 2),
            "p99_ms": round(percentile(ordered, 99), 2),
            "max_ms": round(ordered[-1], 2) if ordered else math.nan,
            "mean_ms": round(sum(ordered) / len(ordered), 2) if ordered else math.nan,
            "errors": self.errors,
            "statuses": self.statuses,
            "req_per_s": round(len(ordered) / self.wall_s, 2) if self.wall_s > 0 else math.nan,
            "wall_s": round(self.wall_s, 3),
            "mean_response_bytes": round(self.bytes_received / len(ordered)) if ordered else 0,
        }


def percentile(ordered: list[float], q: float) -> float:
    """Nearest-rank percentile of an ascending list (the smallest value with at least q % at or below it)."""
    if not ordered:
        return math.nan
    rank = max(1, math.ceil(q / 100 * len(ordered)))
    return ordered[rank - 1]


async def run_level(
    client: httpx.AsyncClient,
    request: RequestFn,
    *,
    requests: int,
    concurrency: int,
    expect: frozenset[int] = frozenset({200}),
) -> LevelResult:
    latencies: list[float] = []
    statuses: Counter[str] = Counter()
    received = 0
    errors = 0
    counter = iter(range(requests))

    async def worker() -> None:
        nonlocal received, errors
        for number in counter:
            started = time.perf_counter()
            try:
                response = await request(client, number)
                body = response.content
                status = str(response.status_code)
                failed = response.status_code not in expect
            except httpx.HTTPError as exc:
                body, status, failed = b"", type(exc).__name__, True
            latencies.append((time.perf_counter() - started) * 1000)
            statuses[status] += 1
            received += len(body)
            errors += int(failed)

    started = time.perf_counter()
    await asyncio.gather(*(worker() for _ in range(concurrency)))
    wall = time.perf_counter() - started
    return LevelResult(
        requests=requests,
        concurrency=concurrency,
        latencies_ms=latencies,
        errors=errors,
        statuses=dict(statuses),
        wall_s=wall,
        bytes_received=received,
    )


def client_for(base_url: str, concurrency: int, headers: dict[str, str] | None = None) -> httpx.AsyncClient:
    limits = httpx.Limits(max_connections=concurrency, max_keepalive_connections=concurrency)
    return httpx.AsyncClient(base_url=base_url, limits=limits, timeout=120.0, headers=headers or {})
