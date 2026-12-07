"""Where the in-app backtest spends its time: one backtest of the demo tenant (default in-app families,
production settings) under ``cProfile``; writes the cumulative time of the slowest functions of Stockwright,
LightGBM and statsforecast.

cProfile adds overhead, so the total is longer than the unprofiled job in ``jobs.json``; use the shares, not
the absolute seconds.

Usage: ``python -m benchmarks.profile_backtest``
"""

from __future__ import annotations

import cProfile
import pstats
import uuid

from benchmarks.common import (
    Recorder,
    app_env,
    build_platform,
    load_config,
    settings_from_env,
    throwaway_database,
    workdir,
)
from benchmarks.jobs import _access, seed_demo_data
from stockwright.app.db import utcnow
from stockwright.app.services import backtests

TOP = 25
PACKAGES = ("/src/stockwright/", "/site-packages/lightgbm/", "/site-packages/statsforecast/")


def main() -> int:
    config = load_config()
    recorder = Recorder("profile_backtest", config)
    with throwaway_database(config) as database, workdir() as directory:
        env = app_env(database, directory, "http://127.0.0.1:8132")
        platform = build_platform(settings_from_env(env))
        try:
            user_id, org_id = seed_demo_data(env)
            access = _access(platform, user_id, org_id)
            with platform.database.transaction() as db:
                protocol = backtests.protocol_for(platform.settings, None)
                backtest_id: uuid.UUID = backtests.create_backtest_record(
                    db, access, protocol, now=utcnow(), job_id=None
                ).id
            profiler = cProfile.Profile()
            with recorder.measure(
                "backtest_profiled", tenant="demo (42 SKUs)", families=list(protocol.families)
            ):
                profiler.enable()
                backtests.run_backtest_job(platform.database, platform.settings, org_id, backtest_id)
                profiler.disable()
        finally:
            platform.database.dispose()
    stats = pstats.Stats(profiler)
    rows = []
    for (path, line, name), (_calls, primitive, _tottime, cumtime, _callers) in stats.stats.items():  # type: ignore[attr-defined]
        if any(package in path for package in PACKAGES):
            module = path.split("/src/")[-1].split("/site-packages/")[-1]
            rows.append(
                {
                    "function": f"{module}:{line}({name})",
                    "calls": primitive,
                    "cumulative_s": round(cumtime, 3),
                }
            )
    rows.sort(key=lambda row: row["cumulative_s"], reverse=True)
    recorder.write({"top_functions": rows[:TOP]})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
