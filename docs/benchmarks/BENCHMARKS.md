# Performance benchmarks

These benchmarks measure how Stockwright's data path, API and jobs behave as a tenant grows. Three scale
problems were found and fixed. Each fix was measured before and after on the same synthetic data.

- **Run:** 2026-12-07 on one laptop.
- **Raw results:** [`benchmarks/results/2026-12-07/`](../../benchmarks/results/2026-12-07/). There is one JSON file
  per run. Each file records the command, the environment, and the load average before and after every
  measurement.
- **Tables:** printed by `python -m benchmarks.report benchmarks/results/2026-12-07` and copied here unchanged.

Every number in this document comes from those files. Run-to-run variation was not studied beyond the
repeated API run in [API latency](#api-latency). Read the timings as orders of magnitude, not as
precise values (see [Limits](#limits)).

## Summary

**Fixed** (code in `src/stockwright/app/services/uploads.py` and `catalog.py`; tests in
`tests/product/test_scale.py`):

| Problem | Before | After |
|---|---|---|
| Demand rebuild, 100,000 order lines / 1,000 SKUs | 10.22 s | 0.96 s |
| Demand rebuild, 300,000 lines | 9.61 s, peak RSS +166.1 MB | 1.09 s, +8.2 MB |
| Bulk order ingest, 300,000 lines | 16.42 s | 9.31 s |
| Weekly order upload (3,140 lines) onto 296,860 stored lines | 0.56 s, all 74,215 stored order ids loaded | 0.25 s, 0 ids loaded |
| `GET catalog/{sku}`, 1,000 SKUs, concurrency 1 | p50 21.47 ms, 45.38 req/s | p50 9.02 ms, 106.34 req/s |
| `GET catalog/{sku}`, concurrency 4 | 53.83 req/s | 239.0 req/s |

**Measured but not changed** (owners and suggestions under [Interpretation](#interpretation)):

- **Proposal creation stays inside the request.**
  - At 1,000 SKUs, `POST /order-proposals` took a p50 of 860.20 ms in the first API run and 711.53 ms in the
    second. The service call alone took 0.72 to 0.84 s.
  - Sample paths are already computed in chunks of 250 SKUs. At 1,000 SKUs that keeps the traced peak
    memory at 92.6 MB, against 339.7 MB in one call.
  - The API contract was not changed.
- **The in-app backtest is the slowest job.**
  - With the default seven families: 54.09 s for the 42-SKU demo and 187.06 s for 200 synthetic SKUs, with a
    maximum RSS of 489.7 MB and 979.4 MB.
  - LightGBM boosting took 36.51 s of the 52.23 s profiled demo backtest.
- **The catalogue page is limited by the database.** Its throughput stays at about 43 to 53 req/s at every
  concurrency against the 1-CPU PostgreSQL container. The page query reads every demand row of the tenant
  to find the panel's last week.
- **`GET order-proposals/{id}` returns about 1.13 MB** (uncompressed) for 1,000 lines: 1,131,232 bytes in the
  first API run and 1,131,545 in the second.

## Environment

The environment is recorded in every result file (`environment`), captured by
`benchmarks/common.environment()`.

| Item | Value |
|---|---|
| Machine | `sysctl hw.model` Mac17,2, `machdep.cpu.brand_string` Apple M5 |
| CPUs and memory | `hw.ncpu` 10, `hw.memsize` 17179869184 bytes (16 GiB) |
| OS | macOS 26.7.1 |
| Python | 3.12.13 (`.venv`) |
| PostgreSQL | 17.12 (`postgres:17-alpine`): shared_buffers 128MB, work_mem 4MB, max_connections 100 |

PostgreSQL runs in Docker inside the colima VM `p1`, so its capacity is much smaller than the laptop's:

- **Container:** capped at **1 CPU and 512 MiB** (`docker --context colima-p1 inspect stockwright-pg`:
  NanoCpus 1000000000, Memory 536870912).
- **VM:** 4 CPUs and 4 GiB (`colima list`).
- **Clients:** the API, the worker code and the load generator run on the host. Every database round trip
  crosses into the VM.

**Load.** The 1-minute load average stayed between 2.0 and 7.7 during the runs. Other work was running on
the laptop.

- **Gate:** before every measurement, a 1-minute load above 8 makes the benchmark wait 60 s and check
  again, up to three times. If the load is still above 8, the measurement runs and is flagged `noisy`.
- **Result:** no measurement needed to wait or was flagged.
- **Highest loads:** at the end of the first API run (start of `create_proposal`: 7.67) and during the
  demo backtest (5.24 at its start).
- **Tables:** the load columns show the load before and after each measurement.

## Method

Each benchmark script runs alone (`make bench` runs them one after another):

- **Database:** a throwaway database on the local test server, bootstrapped exactly like production by
  `tests/db_support.py`. That means `deploy/postgres/init.sql`, the owner and runtime roles, and the Alembic
  migrations. The application connects as the runtime role, under row-level security. The database is
  dropped at the end.
- **Settings:** production defaults except the database URL, a random encryption key, a temporary artifact
  and outbox directory, `STOCKWRIGHT_ENVIRONMENT=development` (plain HTTP on 127.0.0.1), and an upload cap of
  100 MiB.
- **Synthetic data** (`benchmarks/common.synthetic_lines`):
  - order lines over 104 weeks ending with the last complete week;
  - each SKU has a log-normal popularity and a random-walk level;
  - about four lines share an order id, a timestamp and a customer id;
  - 20 % of orders have no customer id, so stored customer references mix values and NULLs;
  - quantities are geometric with a mean of about 3, and each SKU's price varies by up to ±3 %.
- **Memory:** in-process steps record the RSS growth over the step, sampled every 5 ms. Freed memory is not
  always returned to the OS, so growth within one long-lived process is approximate and can be 0 when earlier
  steps already grew the heap. Jobs run in a fresh process that reports its own maximum resident set size
  (`getrusage`). The ML microbenchmarks use `tracemalloc`.

### Scale (`benchmarks/scale.py`)

For each size (10,000 lines / 200 SKUs; 100,000 / 1,000; 300,000 / 1,000) a fresh database and tenant on
the business plan go through these steps. Each step calls the same service functions as the worker and the
API, in-process.

1. `ingest_bulk`: all weeks but the last, as one gzipped order upload (`uploads.ingest_upload`: parsing,
   contracts, writing).
2. `ingest_reference`: the reference an order upload is validated against. It is built for the last week's
   file, on top of the stored history.
3. `ingest_incremental`: the last week as a second upload.
4. `rebuild_demand`: the weekly panel from all order lines.
5. `build_proposal`: one draft proposal in one transaction, as `POST /order-proposals` makes it (sizes with
   200 and 1,000 SKUs). First, timed as setup: a backtest with `moving_average` (plus the two benchmarks the
   backtest always runs), promotion, a forecast and an inventory snapshot.

The rule was to stop growing the size once a step took more than 60 s. No step did, so all three sizes ran.

**Before and after.**

- `scale-before.json`: run on the code before the fixes (`python -m benchmarks.scale --label before`).
- `scale-after.json`: run with the fixes (`--label after`), on the same data, generated with the same
  seeds.

### API latency (`benchmarks/api_latency.py`, `benchmarks/load.py`)

**Stack.**

- **API:** one `stockwright api` process with one uvicorn worker, as one production container runs it, on
  127.0.0.1:8130. It talks to a seeded database.
- **Demo tenant:** loaded by `stockwright seed-demo` with `moving_average`.
- **Synthetic tenant** (1,000 SKUs, 100,000 order lines with seed 23):
  - product descriptions;
  - a backtest, promotion and forecast;
  - an inventory snapshot and one draft proposal.

**Read endpoints.** Measured against the synthetic tenant, signed in as its owner:

- `GET auth/me`;
- the catalogue page: `catalog?offset=…&limit=50`, offset rotating;
- catalogue search: `catalog?q=item N&limit=50`;
- `catalog/{sku}`, SKU rotating;
- `forecasts/latest?limit=50`;
- `order-proposals/{id}`, with 1,000 lines;
- `monitoring`.

**Load generator.** `benchmarks/load.py` is a closed loop of `c` asyncio workers sharing one httpx client.
For each endpoint and concurrency (1, 4, 16) it sends 50 unmeasured requests, then 500 measured ones.

- **Latency:** from sending the request to the end of the body. Percentiles are nearest-rank.
- **Throughput (req/s):** completed requests over the level's wall time.
- **Errors:** any status other than the expected one, or a transport error.
- **API RSS:** the API process's peak RSS, sampled every 20 ms during the level.

**Sign-in.** Measured separately with 50, 100 and 160 requests at concurrency 1, 4 and 16.

- Passwords are hashed with argon2id at the production RFC 9106 low-memory parameters: time cost 3,
  65,536 KiB, parallelism 4.
- The sign-in rate limits are raised for the run. They would otherwise answer 429 after 30 attempts from one
  address.

**Proposal creation.** `POST /order-proposals` is measured with 10 sequential requests after one warm-up.

**Before and after.**

- **Before:** `api_latency-before.json` is the first run, on code that already had the ingest and rebuild
  fixes but not the catalogue fix (`python -m benchmarks.api_latency`, renamed afterwards).
- **After:** `api_latency-after.json` is the second run, with the catalogue fix.
- **Variation:** none of the other endpoints changed between the runs. Their differences show how much two
  runs vary on this laptop.

### Catalogue queries (`benchmarks/explain_catalog.py`)

The database side of the catalogue, on the same 1,000-SKU tenant, measured without HTTP:

- **Setup:** `VACUUM ANALYZE` first.
- **Queries:** the page query, the single-SKU query and the `bounds` CTE alone (the panel's last week).
- **Timing:** each query runs 3 times unmeasured, then 20 times measured, on one connection and in that
  order, and the median and minimum are recorded. psycopg prepares a statement on its fifth execution, as on
  the API's pooled connections.
- **Plan:** one `EXPLAIN (ANALYZE)` per query. Per-node timing inflates its times, so compare them only with
  each other.
- **Index variant:** the same queries are run again after creating an index on `demand_weekly (org_id,
  week)`. The index is created in the throwaway database only and is not part of the schema.

**Before and after.**

- `explain_catalog-before.json` comes from the version of the script that matched the code before the fix:
  the single-SKU lookup was the page statement with a SKU parameter.
- `explain_catalog-after.json` comes from `--label after`.

### Jobs (`benchmarks/jobs.py`)

**Tenants.** Both are in one throwaway database:

- **Demo:** `stockwright seed-demo --skip-pipeline`, the bundled 42-SKU sample, data only.
- **Synthetic:** 200 SKUs and 20,000 order lines, plus an inventory snapshot.

**Jobs.** For each tenant:

1. a backtest with the default in-app families (naive, seasonal_naive, moving_average, croston_sba, tsb,
   ets, lightgbm) and production settings (12 scored origins, 2,000 bootstrap resamples, 500 sample paths);
2. promotion of its candidate (not timed);
3. a forecast;
4. one weekly cycle. For the demo tenant, the cycle also replays the next sample week.

**Measurement.**

- **Process:** each job runs in a fresh child process. macOS drops `DYLD_*` for protected binaries, so the
  child is started through `/bin/sh`, which sets `DYLD_LIBRARY_PATH` again for LightGBM's libomp.
- **Reported times:** `job s` is the job's own time inside the child. `process s` is the parent's wall time
  for the whole child process, and `max RSS` is the child's peak resident set size from `getrusage`
  (`ru_maxrss`); both include interpreter start-up and imports. The tables below were recorded on macOS
  with `/usr/bin/time -l`, which measured the same process; the harness no longer uses it because `-l` is
  BSD-only (GNU and busybox `time` reject it, and slim Linux images have no `/usr/bin/time`).
- **Time budget:** the 200-SKU backtest took 187 s, which is over the 2-minute budget set for each
  benchmark. It ran once and was not repeated.

### ML microbenchmarks (`benchmarks/ml_micro.py`) and the backtest profile (`benchmarks/profile_backtest.py`)

**Microbenchmarks.** No database. Each step runs once to warm up, then 5 measured times. The traced peak
comes from one more call under `tracemalloc`.

- **Paths and order-up-to levels:** `sample_paths` then `order_up_to` for 1,000 SKUs.
  - Inputs: 500 paths, horizon 8, the 15 library levels, lead time with a mean of 2.5 weeks and CV 0.4,
    review period 1, service level 0.95.
  - Run twice: in chunks of 250 SKUs, as `services/orders.py` does, and in one call.
- **Calibration:** `Calibrator("mondrian")` fitted on 100,000 scored rows and applied to 100,000 rows.

**Backtest profile.** `profile_backtest.py` runs one demo backtest (default families) under `cProfile`. It
records the cumulative time of the slowest Stockwright, LightGBM and statsforecast functions. cProfile adds
overhead and its attribution through generators is not exact, so read the shares, not the seconds.

## Results

### Scale: before and after

The `RSS +MB` columns show the growth over the step; see [Method](#method).

| step | order lines | SKUs | before s | after s | speed-up | before RSS +MB | after RSS +MB | load before (start/end) | load after (start/end) |
|---|---|---|---|---|---|---|---|---|---|
| ingest_bulk | 10,000 | 200 | 0.5696 | 0.3875 | 1.5x | 15.1 | 20.6 | 2.83 / 2.83 | 2.59 / 2.59 |
| ingest_reference | 10,000 | 200 | 0.0105 | 0.0066 | 1.6x | 0.2 | 0.1 | 2.83 / 2.83 | 2.59 / 2.59 |
| ingest_incremental | 10,000 | 200 | 0.0383 | 0.0313 | 1.2x | 0.8 | 0.2 | 2.83 / 2.83 | 2.59 / 2.59 |
| rebuild_demand | 10,000 | 200 | 2.0303 | 0.1879 | 10.8x | 8.3 | 4.5 | 2.83 / 3.01 | 2.59 / 2.59 |
| setup_backtest | 10,000 | 200 | 1.5787 | 1.5899 | 1.0x | 249.1 | 248.7 | 3.01 / 3.01 | 2.59 / 2.54 |
| setup_forecast | 10,000 | 200 | 0.1147 | 0.1178 | 1.0x | 0.6 | 0.4 | 3.01 / 3.01 | 2.54 / 2.54 |
| build_proposal | 10,000 | 200 | 0.1234 | 0.1241 | 1.0x | 18.6 | 18.8 | 3.01 / 3.01 | 2.54 / 2.54 |
| ingest_bulk | 100,000 | 1000 | 5.4846 | 3.0537 | 1.8x | 83.8 | 88.2 | 3.01 / 3.57 | 2.54 / 2.54 |
| ingest_reference | 100,000 | 1000 | 0.0628 | 0.0426 | 1.5x | 0.2 | 0.0 | 3.57 / 3.57 | 2.54 / 2.54 |
| ingest_incremental | 100,000 | 1000 | 0.2005 | 0.0955 | 2.1x | 5.7 | 0.2 | 3.57 / 3.57 | 2.54 / 2.54 |
| rebuild_demand | 100,000 | 1000 | 10.2157 | 0.9601 | 10.6x | 17.0 | 17.2 | 3.57 / 3.87 | 2.54 / 2.66 |
| setup_backtest | 100,000 | 1000 | 6.2578 | 6.3399 | 1.0x | 966.9 | 609.7 | 3.87 / 3.72 | 2.66 / 2.61 |
| setup_forecast | 100,000 | 1000 | 0.4469 | 0.4361 | 1.0x | 19.8 | 17.2 | 3.72 / 3.5 | 2.61 / 2.61 |
| build_proposal | 100,000 | 1000 | 0.7203 | 0.7381 | 1.0x | 81.4 | 75.5 | 3.5 / 3.5 | 2.61 / 2.61 |
| ingest_bulk | 300,000 | 1000 | 16.42 | 9.3079 | 1.8x | 161.8 | 177.2 | 3.5 / 3.45 | 2.61 / 3.07 |
| ingest_reference | 300,000 | 1000 | 0.1731 | 0.1326 | 1.3x | 0.0 | 0.0 | 3.45 / 3.45 | 3.07 / 3.07 |
| ingest_incremental | 300,000 | 1000 | 0.5603 | 0.2516 | 2.2x | 16.7 | 0.4 | 3.45 / 3.45 | 3.07 / 3.07 |
| rebuild_demand | 300,000 | 1000 | 9.6096 | 1.0883 | 8.8x | 166.1 | 8.2 | 3.45 / 3.99 | 3.07 / 3.07 |
| setup_backtest | 300,000 | 1000 | 6.4888 | 7.0647 | 0.9x | 836.1 | 639.8 | 3.99 / 3.68 | 3.07 / 3.31 |
| setup_forecast | 300,000 | 1000 | 0.4415 | 0.5726 | 0.8x | 0.1 | 93.3 | 3.68 / 3.68 | 3.31 / 3.31 |
| build_proposal | 300,000 | 1000 | 0.7316 | 0.8425 | 0.9x | 72.0 | 28.6 | 3.68 / 3.68 | 3.31 / 3.31 |

**What the reference loaded** (`result` of `ingest_reference`):

| Stored order lines | Order ids loaded, before | Order ids loaded, after | SKU statistics rows, before | SKU statistics rows, after |
|---|---|---|---|---|
| 9,900 | 2,475 | 0 | 200 | 56 |
| 98,908 | 24,727 | 0 | 999 | 474 |
| 296,860 | 74,215 | 0 | 1,000 | 692 |

The setup steps and `build_proposal` run the same code before and after. Their differences (up to 0.8x and
1.2x, and the RSS columns) are run-to-run variation and allocator state, not effects of the fixes.

### API latency

**Second run (after the catalogue fix).** `c` is concurrency, latencies are in ms, and `bytes` is the mean
response size.

| endpoint | c | n | p50 ms | p95 ms | p99 ms | max ms | errors | req/s | bytes | API RSS MB | load |
|---|---|---|---|---|---|---|---|---|---|---|---|
| auth_me | 1 | 500 | 3.33 | 4.96 | 6.09 | 6.23 | 0 | 284.48 | 404 | 299.9 | 2.08 / 2.08 |
| auth_me | 4 | 500 | 4.96 | 7.5 | 7.89 | 8.63 | 0 | 747.11 | 404 | 300.6 | 2.08 / 2.08 |
| auth_me | 16 | 500 | 14.86 | 93.63 | 141.68 | 242.7 | 0 | 533.14 | 404 | 302.5 | 2.08 / 2.0 |
| catalog_page | 1 | 500 | 22.03 | 28.4 | 33.82 | 45.42 | 0 | 43.52 | 23,791 | 303.0 | 2.0 / 2.44 |
| catalog_page | 4 | 500 | 89.46 | 102.54 | 105.73 | 113.43 | 0 | 51.64 | 23,791 | 282.9 | 2.44 / 3.0 |
| catalog_page | 16 | 500 | 384.37 | 587.12 | 698.04 | 793.43 | 0 | 43.13 | 23,791 | 285.0 | 2.84 / 2.47 |
| catalog_search | 1 | 500 | 21.4 | 24.41 | 25.89 | 32.29 | 0 | 45.65 | 6,886 | 285.1 | 2.47 / 2.69 |
| catalog_search | 4 | 500 | 89.23 | 101.66 | 105.9 | 110.76 | 0 | 52.17 | 6,886 | 284.7 | 2.69 / 2.82 |
| catalog_search | 16 | 500 | 385.69 | 513.5 | 634.4 | 696.3 | 0 | 43.41 | 6,886 | 285.3 | 3.07 / 3.13 |
| catalog_sku | 1 | 500 | 9.02 | 11.61 | 12.49 | 15.76 | 0 | 106.34 | 7,767 | 285.5 | 3.13 / 3.04 |
| catalog_sku | 4 | 500 | 11.88 | 43.82 | 49.13 | 52.77 | 0 | 239.0 | 7,767 | 285.5 | 3.04 / 3.04 |
| catalog_sku | 16 | 500 | 91.8 | 117.5 | 167.15 | 205.14 | 0 | 184.52 | 7,767 | 286.0 | 3.04 / 3.43 |
| forecasts_latest | 1 | 500 | 8.3 | 10.48 | 11.44 | 15.71 | 0 | 117.34 | 6,222 | 286.1 | 3.43 / 3.4 |
| forecasts_latest | 4 | 500 | 11.89 | 14.5 | 17.47 | 40.89 | 0 | 324.81 | 6,222 | 286.2 | 3.4 / 3.4 |
| forecasts_latest | 16 | 500 | 51.84 | 83.18 | 105.08 | 117.14 | 0 | 291.44 | 6,222 | 287.2 | 3.4 / 3.45 |
| proposal_detail | 1 | 500 | 22.35 | 49.73 | 52.45 | 56.57 | 0 | 37.6 | 1,131,545 | 297.1 | 3.45 / 3.64 |
| proposal_detail | 4 | 500 | 83.02 | 94.49 | 99.26 | 104.47 | 0 | 53.13 | 1,131,545 | 307.1 | 3.64 / 4.12 |
| proposal_detail | 16 | 500 | 319.18 | 361.39 | 383.13 | 418.16 | 0 | 50.59 | 1,131,545 | 325.9 | 4.12 / 3.86 |
| monitoring | 1 | 500 | 6.32 | 8.13 | 9.19 | 10.61 | 0 | 154.77 | 805 | 325.0 | 3.86 / 3.79 |
| monitoring | 4 | 500 | 9.46 | 12.61 | 15.31 | 17.61 | 0 | 402.07 | 805 | 324.9 | 3.79 / 3.79 |
| monitoring | 16 | 500 | 36.27 | 64.95 | 107.33 | 186.52 | 0 | 414.68 | 805 | 324.9 | 3.79 / 3.79 |
| login | 1 | 50 | 28.15 | 30.66 | 31.99 | 31.99 | 0 | 35.02 | 81 | 325.0 | 3.79 / 3.79 |
| login | 4 | 100 | 57.63 | 65.49 | 70.08 | 73.65 | 0 | 68.37 | 81 | 517.1 | 3.79 / 4.69 |
| login | 16 | 160 | 203.06 | 325.34 | 423.76 | 483.11 | 0 | 71.72 | 81 | 581.1 | 4.69 / 4.69 |
| create_proposal | 1 | 10 | 711.53 | 728.87 | 728.87 | 728.87 | 0 | 1.4 | 1,131,545 | 722.5 | 4.69 / 4.5 |

Setup of that run, in seconds:

| step | s | load |
|---|---|---|
| setup_seed_demo | 2.1977 | 2.11 / 2.11 |
| setup_ingest_catalogue | 4.1218 | 2.11 / 2.19 |
| setup_backtest | 6.2326 | 2.19 / 2.09 |
| setup_forecast | 0.4553 | 2.09 / 2.09 |

**Both runs side by side.** Only `catalog_sku` changed code between the runs. Every other row shows run-to-run
variation. The first run ended at a higher load (up to 7.67, against 4.69), and for example `monitoring`
at c=1 moved from 9.11 to 6.32 ms and `login` at c=1 from 42.12 to 28.15 ms. Differences of that size
between two runs are noise on this laptop.

| endpoint | c | p50 before | p50 after | p95 before | p95 after | req/s before | req/s after | errors |
|---|---|---|---|---|---|---|---|---|
| auth_me | 1 | 3.04 | 3.33 | 5.1 | 4.96 | 304.87 | 284.48 | 0 / 0 |
| auth_me | 4 | 5.03 | 4.96 | 7.56 | 7.5 | 741.27 | 747.11 | 0 / 0 |
| auth_me | 16 | 17.84 | 14.86 | 100.78 | 93.63 | 525.98 | 533.14 | 0 / 0 |
| catalog_page | 1 | 21.73 | 22.03 | 24.28 | 28.4 | 44.9 | 43.52 | 0 / 0 |
| catalog_page | 4 | 89.17 | 89.46 | 101.37 | 102.54 | 50.91 | 51.64 | 0 / 0 |
| catalog_page | 16 | 313.98 | 384.37 | 511.71 | 587.12 | 45.88 | 43.13 | 0 / 0 |
| catalog_search | 1 | 22.69 | 21.4 | 26.19 | 24.41 | 43.48 | 45.65 | 0 / 0 |
| catalog_search | 4 | 88.13 | 89.23 | 99.41 | 101.66 | 53.43 | 52.17 | 0 / 0 |
| catalog_search | 16 | 318.3 | 385.69 | 513.53 | 513.5 | 45.91 | 43.41 | 0 / 0 |
| catalog_sku | 1 | 21.47 | 9.02 | 23.96 | 11.61 | 45.38 | 106.34 | 0 / 0 |
| catalog_sku | 4 | 87.52 | 11.88 | 99.52 | 43.82 | 53.83 | 239.0 | 0 / 0 |
| catalog_sku | 16 | 117.24 | 91.8 | 205.38 | 117.5 | 113.99 | 184.52 | 0 / 0 |
| forecasts_latest | 1 | 7.73 | 8.3 | 9.79 | 10.48 | 125.04 | 117.34 | 0 / 0 |
| forecasts_latest | 4 | 11.63 | 11.89 | 13.85 | 14.5 | 337.73 | 324.81 | 0 / 0 |
| forecasts_latest | 16 | 48.68 | 51.84 | 83.53 | 83.18 | 299.07 | 291.44 | 0 / 0 |
| proposal_detail | 1 | 22.59 | 22.35 | 51.83 | 49.73 | 37.23 | 37.6 | 0 / 0 |
| proposal_detail | 4 | 92.09 | 83.02 | 117.77 | 94.49 | 44.78 | 53.13 | 0 / 0 |
| proposal_detail | 16 | 448.28 | 319.18 | 543.13 | 361.39 | 35.87 | 50.59 | 0 / 0 |
| monitoring | 1 | 9.11 | 6.32 | 14.69 | 8.13 | 102.31 | 154.77 | 0 / 0 |
| monitoring | 4 | 15.72 | 9.46 | 24.02 | 12.61 | 234.82 | 402.07 | 0 / 0 |
| monitoring | 16 | 62.11 | 36.27 | 87.76 | 64.95 | 245.49 | 414.68 | 0 / 0 |
| login | 1 | 42.12 | 28.15 | 53.52 | 30.66 | 23.1 | 35.02 | 0 / 0 |
| login | 4 | 66.98 | 57.63 | 99.34 | 65.49 | 55.42 | 68.37 | 0 / 0 |
| login | 16 | 245.67 | 203.06 | 380.76 | 325.34 | 60.57 | 71.72 | 0 / 0 |
| create_proposal | 1 | 860.2 | 711.53 | 884.12 | 728.87 | 1.17 | 1.4 | 0 / 0 |

### Catalogue queries

All times are in ms. `code` says which code the run used: before or after the fix.

| code | query | schema | median ms | min ms | EXPLAIN exec ms | bounds CTE ms | load |
|---|---|---|---|---|---|---|---|
| before | catalog_page | schema_as_is | 17.43 | 17.08 | 32.61 | 10.26 | 3.36 / 3.36 |
| before | catalog_sku | schema_as_is | 16.41 | 16.16 | 10.41 | 10.27 | 3.36 / 3.36 |
| before | bounds_only | schema_as_is | 4.49 | 4.34 | 10.19 |  | 3.36 / 3.36 |
| before | catalog_page | with_index_org_id_week | 13.22 | 13.03 | 24.62 | 0.01 | 3.36 / 3.36 |
| before | catalog_sku | with_index_org_id_week | 11.89 | 11.78 | 0.11 | 0.01 | 3.36 / 3.36 |
| before | bounds_only | with_index_org_id_week | 0.29 | 0.24 | 0.01 |  | 3.36 / 3.36 |
| after | catalog_page | schema_as_is | 16.84 | 16.53 | 31.42 | 9.74 | 2.21 / 2.21 |
| after | catalog_sku | schema_as_is | 4.53 | 4.43 | 10.02 | 9.93 | 2.21 / 2.21 |
| after | bounds_only | schema_as_is | 4.32 | 4.19 | 9.97 |  | 2.21 / 2.21 |
| after | catalog_page | with_index_org_id_week | 12.74 | 12.64 | 21.81 | 0.01 | 2.21 / 2.21 |
| after | catalog_sku | with_index_org_id_week | 0.38 | 0.36 | 0.09 | 0.01 | 2.21 / 2.21 |
| after | bounds_only | with_index_org_id_week | 0.28 | 0.23 | 0.01 |  | 2.21 / 2.21 |

The `before` single-SKU row shows the problem. EXPLAIN, which plans the statement afresh, says it executes
in about 10 ms. Yet it takes 16.41 ms on a connection that has just run page queries, because PostgreSQL
switched the shared prepared statement to a generic plan, which computes every SKU's statistics.

### Jobs

| job | tenant | job s | process s | max RSS MB | gate | load |
|---|---|---|---|---|---|---|
| backtest | demo (42 SKUs) | 54.089 | 55.19 | 489.7 | promote | 5.24 / 4.38 |
| forecast | demo (42 SKUs) | 0.179 | 1.27 | 254.5 |  | 4.38 / 4.38 |
| weekly_cycle | demo (42 SKUs) | 0.453 | 1.36 | 276.2 |  | 4.38 / 4.38 |
| backtest | synthetic (200 SKUs) | 187.063 | 188.1 | 979.4 | promote | 4.38 / 2.85 |
| forecast | synthetic (200 SKUs) | 0.377 | 1.5 | 266.9 |  | 2.85 / 2.85 |
| weekly_cycle | synthetic (200 SKUs) | 0.776 | 1.6 | 343.5 |  | 2.85 / 2.71 |

Both gates promoted the candidate, with p = 0.0012 for the demo and p = 0.0006 for the synthetic tenant. The
demo cycle replayed the sample week of 2011-09-12.

### ML microbenchmarks

| step | chunk | median s | min s | traced peak MB | load |
|---|---|---|---|---|---|
| paths_order_up_to_chunked | 250 | 0.2128 | 0.2075 | 92.6 | 2.7 / 2.7 |
| paths_order_up_to_single | 1000 | 0.2336 | 0.2144 | 339.7 | 2.7 / 2.7 |
| calibration_fit |  | 0.1081 | 0.0974 | 35.2 | 2.7 / 2.7 |
| calibration_apply |  | 0.0366 | 0.0356 | 61.0 | 2.7 / 2.7 |

### Backtest profile (demo, default families, under cProfile; 52.23 s in total)

| function | calls | cumulative s |
|---|---|---|
| stockwright/app/services/backtests.py:1293(run_backtest_job) | 2 | 50.839 |
| stockwright/ml/backtest.py:190(run_backtest) | 2 | 42.104 |
| stockwright/ml/models/base.py:100(fit) | 139 | 39.372 |
| lightgbm/basic.py:4198(update) | 31500 | 36.507 |
| stockwright/app/services/backtests.py:601(compute_backtest) | 2 | 7.72 |
| stockwright/app/services/backtests.py:823(_final_model) | 1 | 7.667 |
| stockwright/ml/models/base.py:109(predict) | 155 | 4.267 |
| stockwright/ml/models/gbm.py:125(_predict) | 22 | 2.559 |
| lightgbm/basic.py:3691(__init__) | 105 | 2.042 |
| stockwright/ml/backtest.py:123(_run_model) | 8 | 1.949 |

## What was changed

Each change keeps the old behaviour; `tests/product/test_scale.py` checks that.

1. **Demand rebuild** (`uploads.rebuild_demand`).
   - **Before:** every order line was loaded into pandas, then each panel row was inserted through the ORM
     bulk insert. That insert opens a new statement whenever a row's set of NULL columns changes, so the
     panel's weeks without a sale (`mean_price` NULL) split the insert into many small statements.
   - **Weekly sums in SQL:** the lines are now summed per (SKU, Monday 00:00 UTC week) in SQL
     (`date_trunc('week', ordered_at AT TIME ZONE 'UTC')`, with sum, average price, count and minimum
     quantity). The library's `to_weekly` builds the panel from those sums. One row per SKU-week has the same
     sum and mean, so the panel logic is unchanged and still lives in one place (gap filling, closures, the
     in-progress week, the panel end).
   - **Unchanged checks:** a line with a quantity of 0 or less still raises `to_weekly`'s error. The
     concurrent-ingest check now compares the summed line count, read in the same snapshot.
   - **Writes:** the panel is inserted as one array per column (`INSERT … SELECT FROM unnest(...)`), in
     statements of up to 50,000 rows.
   - **Test:** checks the result against the previous line-level path on data with fractional quantities,
     a week boundary, a timestamp with a UTC offset, a closure week and an in-progress week (`rtol` 1e-12).
2. **Order ingest** (`uploads._validate`, `ingest_reference`, `_insert_order_lines`).
   - **What the reference reads:** validation only looks up the file's own order ids and SKUs. The
     reference now matches the file's ids in the database (`order_id = ANY(...)`) instead of loading every
     stored id, and computes the medians for the file's SKUs only.
   - **Unchanged duplicate check:** the duplicate test still runs on the stripped cells, as the contracts
     strip them. The write-time re-check under the advisory lock is unchanged.
   - **Batching:** order lines are inserted with `render_nulls=True`, so blank and present customer
     references no longer split a batch into separate statements.
   - **Test:** checks that one upload with mixed customers is one `INSERT` for its order lines and one for
     its panel.
3. **Catalogue SKU detail** (`catalog.catalog_entry`).
   - **Before:** the single-SKU lookup shared the page statement, with an "all SKUs or this one" predicate.
     A pooled connection prepares that statement after five executions, and PostgreSQL may then switch to a
     generic plan, settled by page requests. That plan computes every SKU's statistics and filters
     afterwards.
   - **After:** the lookup has its own statement, ending in `WHERE sku = :sku`. Every plan pushes that
     predicate into the per-SKU aggregates.
   - **Test:** checks that the entry equals the page's item, and that under `plan_cache_mode =
     force_generic_plan` the demand scan is restricted by the SKU parameter, whether the planner picks an
     index, bitmap or sequential scan. The old statement's generic plan is not, in any of the three.

Not changed: the API contract, the frontend and the ML library.

## Interpretation

**Order data path.**

- **Rebuild:** the demand rebuild was the worst scale problem. At 100,000 lines it took 10.22 s, and it ran
  after every order upload and in every weekly cycle. A cProfile run during this work (not kept) put most of
  the time in the panel insert, which the ORM split into many statements. It now takes about
  1 s at 100,000 and at 300,000 lines.
- **Memory:** the rebuild's memory no longer grows with the number of order lines. At 300,000 lines the RSS
  growth fell from 166.1 MB to 8.2 MB, because only one row per SKU-week reaches Python.
- **Bulk ingest:** at 300,000 lines it still takes 9.31 s. The remaining time goes to parsing, the contracts
  and inserting about 300,000 rows (each with a Python-generated id and a keyed customer hash) into a
  database capped at one CPU. That is acceptable for a worker job.
- **Duplicate check:** the reference no longer grows with the stored history, but the order-id match is
  still a scan of the tenant's lines, because `order_lines` has no index on `order_id`. The whole reference
  query takes 0.13 s at 296,860 stored lines. An index on `order_lines (org_id, order_id)` would make that
  check an index probe. It also needs a migration, so it is left to the schema owner.

**Proposals.**

- **Timing:** at 1,000 SKUs, the service call takes 0.72 to 0.84 s and the HTTP request 0.71 to 0.88 s
  (p50 and max over two runs). That is far inside the 60 s limit on idle transactions and the request
  timeout.
- **Memory:** paths are computed in chunks of 250 SKUs (`DECISION_SKU_CHUNK`). Without chunking, the traced
  peak for 1,000 SKUs is 339.7 MB instead of 92.6 MB.
- **Decision:** the API contract and the frontend were left as they are, so proposals are still created
  synchronously.
- **API process memory:** it peaked at 654.7 MB and 722.5 MB during the 10 proposal requests, but that
  process had already grown during the sign-in levels just before (581.1 MB at c=16 in the second run), so
  the share caused by proposals is not isolated.
- **Larger catalogues (not measured):** 3,000 to 5,000 SKUs, up to the Team plan's 5,000-SKU limit, were not
  measured. Moving creation to a job (202 plus a job id) is the next step if those requests prove too slow.

**Catalogue.**

- **Fixed:** the single-SKU lookup now costs the database 4.53 ms, against 16.41 ms on a connection whose
  plan cache had been settled by page queries.
- **Page and search:** these requests still compute class and statistics for every SKU, about 17 ms of
  database time at 1,000 SKUs. On the 1-CPU database container that caps throughput at about 43 to 53 req/s,
  whatever the concurrency, so p50 grows with c (22, 89 and 384 ms at c = 1, 4 and 16).
- **The `bounds` CTE:** about 10 ms of the page plan (EXPLAIN timing) and about 4.3 ms on its own. It reads
  every demand row of the tenant.
- **Suggested index:** `demand_weekly (org_id, week)` turns `bounds` into a 0.28 ms lookup. It lowers the
  page query from 16.84 to 12.74 ms and the SKU lookup from 4.53 to 0.38 ms (measured in a throwaway
  database). That needs a migration and is left to the schema owner.
- **Beyond the index:** keeping per-SKU statistics up to date in the rebuild would make the page cost
  independent of history length.

**Other endpoints.**

- **Light endpoints:** `auth/me`, `forecasts/latest` and `monitoring` stay under 10 ms p50 at c=1 and serve
  117 to 747 req/s from one process (second run).
- **Proposal detail:** `order-proposals/{id}` returns about 1.13 MB of JSON for 1,000 lines and serves 37 to
  53 req/s, limited by serialisation in the API process.
  - nginx in the compose stack gzips `application/json` (`deploy/static/nginx.conf`); that was not measured
    here.
  - Paging the lines would change the API contract.
- **Sign-in:** argon2id dominates. At c=1 it takes 28 to 42 ms (p50, two runs). In the second run the API
  process went from 325.0 MB at c=1 to peaks of 517.1 MB at c=4 and 581.1 MB at c=16.

**Backtest** (owners: ML library and `services/backtests.py`).

- **Speed:** with the default families it takes about 54 s for 42 SKUs and 187 s for 200 SKUs, at up to
  979.4 MB maximum RSS. It is the slowest and most memory-hungry part of the product.
- **Where the time goes:** in the profile, 36.5 s of 52.2 s are LightGBM boosting: 31,500 iterations over
  105 boosters. 105 is 7 times the 15 quantile levels, which is consistent with one booster per level for
  each fit.
- **Memory:** even with `moving_average` alone, a 1,000-SKU backtest grew the process RSS by 609.7 to
  966.9 MB.
- **Untested at larger sizes:** if the time per SKU stayed the same, a catalogue of several thousand SKUs
  would take hours. That was not measured.
- **Options for the owners:** fewer quantile boosters (for example, one model with quantile outputs, or
  fewer levels before calibration), fewer refits, or LightGBM only for SKUs with enough history.
- **Isolation:** the job already runs without a database transaction, so it only blocks a worker slot.

## Limits

- **One laptop, one run per configuration** (two runs for the API). There are no confidence intervals. The
  repeated API run shows that unchanged endpoints can differ by up to about 70 % between runs (for example
  `monitoring` c=4: 234.82 and 402.07 req/s, at loads of 6.82 and 3.79), so trust only differences well
  beyond that, or ones that repeat.
- **PostgreSQL is capped at 1 CPU and 512 MiB in a VM.** Every database-bound number (catalogue,
  ingest, rebuild) would differ on a dedicated database server. Round trips into the VM add latency that a
  same-host or same-network database would not have.
- **Background load.** The host was not idle: load averages between 2.0 and 7.7. No measurement crossed the
  gate's threshold of 8, but higher load raises latencies. The first API run's later levels ran at loads of
  6 to 7.7.
- **Synthetic data.** The demand shapes, lines per order, guest share and price noise are generated, not
  taken from a merchant. The demo backtest is the only one on real (sampled) data.
- **Memory figures.** In-process RSS growth depends on allocator state, and the job processes' peak RSS
  includes imports. Compare memory figures only within one table.
- **Untested setups:**
  - the load generator ran on the same machine as the API;
  - no TLS, no nginx and no network;
  - one API process, with no multi-container scaling;
  - the worker processes were not measured under concurrent jobs.
- **Sizes not measured:** catalogues above 1,000 SKUs for proposals and the API, and above 200 SKUs for the
  full-family backtest. These were not run, to keep the machine load and each benchmark's time modest.

## How to reproduce

**Prerequisites.**

- The PostgreSQL test server on 127.0.0.1:54329; set `STOCKWRIGHT_BENCH_ADMIN_URL` for another server.
- `.venv` installed.
- Port 8130 free.
- Sizes, ports and request counts are in `benchmarks/config.json`.

**Run.**

```bash
make bench           # scale, ML micro, jobs, API latency (several minutes)
make bench-profile   # cProfile of one demo backtest

# individual scripts, as run for this document
HF_HUB_OFFLINE=1 DYLD_LIBRARY_PATH=$PWD/.venv/lib/python3.12/site-packages/torch/lib \
  .venv/bin/python -m benchmarks.scale --label before   # on the code before the fixes
HF_HUB_OFFLINE=1 DYLD_LIBRARY_PATH=... .venv/bin/python -m benchmarks.scale --label after
HF_HUB_OFFLINE=1 DYLD_LIBRARY_PATH=... .venv/bin/python -m benchmarks.api_latency --label after
HF_HUB_OFFLINE=1 DYLD_LIBRARY_PATH=... .venv/bin/python -m benchmarks.jobs
.venv/bin/python -m benchmarks.ml_micro
HF_HUB_OFFLINE=1 DYLD_LIBRARY_PATH=... .venv/bin/python -m benchmarks.profile_backtest
.venv/bin/python -m benchmarks.explain_catalog --label after
.venv/bin/python -m benchmarks.report benchmarks/results/<date>   # the tables above
```

**Results.** Files go to `benchmarks/results/<UTC date>/`. Set `STOCKWRIGHT_BENCH_DATE` to write them
elsewhere: a name is a directory under `benchmarks/results/`, an absolute path is used as it is. Every script
drops its throwaway database and stops the API process it started, even when it fails.
