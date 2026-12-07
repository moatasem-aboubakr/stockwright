# Reliability: failure injection, database integrity and backups

This document records what happens when parts of Stockwright fail. Each experiment injects a failure into
local processes and throwaway databases, then compares the observed behaviour with the designed behaviour in
[ARCHITECTURE §11](../architecture/ARCHITECTURE.md#11-failure-handling). The operator's procedures are in
[RUNBOOK.md](RUNBOOK.md); the signals are in [OBSERVABILITY.md](OBSERVABILITY.md).

Every number below comes from a command shown with it, run on 2026-12-07 on the development machine:

- Apple M5, 10 cores, 16 GiB (`sysctl -n machdep.cpu.brand_string hw.ncpu hw.memsize`);
- PostgreSQL 17.12 in a colima VM with 4 CPUs and 3.8 GiB (`docker --context colima-p1 info`);
- Python 3.12.13.

The machine was shared with other work, so each timing gives the 1, 5 and 15 minute load averages at the time.
The timings are from a laptop. They show the order of magnitude, not production capacity.

## 1. How to reproduce

```sh
# The failure-injection and integrity suite: 48 tests, 50.8 s at load 2.87 / 4.04 / 3.82 (review re-run).
STOCKWRIGHT_TEST_PG_EXEC="docker --context colima-p1 exec -i stockwright-pg" HF_HUB_OFFLINE=1 \
    .venv/bin/python -m pytest tests/reliability -q -p no:cacheprovider

# The backup and restore drill on the bundled demo dataset (section 3); prints a JSON report.
STOCKWRIGHT_TEST_PG_EXEC="docker --context colima-p1 exec -i stockwright-pg" \
    .venv/bin/python tests/reliability/backup_drill.py --repeats 3
STOCKWRIGHT_TEST_PG_EXEC="docker --context colima-p1 exec -i stockwright-pg" \
    .venv/bin/python tests/reliability/backup_drill.py --repeats 2 --extra-order-lines 500000

# The integrity check (section 4.4), as the superuser.
psql -X -v ON_ERROR_STOP=1 -U postgres -d stockwright -f scripts/db_integrity.sql
```

Every test creates its own throwaway databases through `tests/db_support.py`, bootstrapped exactly as in
production, and drops them afterwards. The shared PostgreSQL container is never restarted. A database outage is
injected for one database only: `pg_terminate_backend` ends its connections, and
`ALTER DATABASE … ALLOW_CONNECTIONS false` makes it refuse new ones.

| Test module (`tests/reliability/`) | Covers |
|---|---|
| `test_rel_worker_crash.py` | real `stockwright worker` processes: SIGKILL while computing and while writing, the orphaned child, SIGTERM, the time limit |
| `test_rel_database_outage.py` | connection loss, a database that refuses connections, statement and lock timeouts, pool exhaustion, the worker loop during an outage |
| `test_rel_storage.py` | a full disk during uploads and artifact writes, a missing artifact directory |
| `test_rel_concurrency.py` | duplicate and concurrent submissions, two copies of one job, champion races between two admins |
| `test_rel_clock.py` | which clock each decision uses, and the skew tolerances |
| `test_rel_schema.py` | the migration round trips, ORM drift, the constraint audit, `scripts/db_integrity.sql` |
| `backup_drill.py` | the backup and restore drill (a script, not collected by pytest) |

## 2. Failure-injection experiments

### 2.1 Worker killed (SIGKILL) in the middle of a backtest

- **Hypothesis.** When a worker dies, its job stays `running` until the heartbeat goes stale. A live worker's
  reaper then puts it back in the queue, the re-run finishes it, and nothing is written twice.
- **Method.** The test sets up a 600-SKU × 72-week demand panel and queues a backtest. It starts a real
  `stockwright worker` in its own process group, with heartbeat 0.5 s, stale threshold 3 s and backoff 0, and
  kills the whole group (the worker and the job's child) with SIGKILL. It does this at two moments:
  - `computing`: 0.3 s after the backtest reached `running`. No result was committed yet, and the child was not
    waiting on a lock.
  - `writing`: the computation had finished and the result transaction was open. The test holds a row lock on the
    backtest, waits until the child blocks on it (`pg_stat_activity.wait_event_type = 'Lock'`), and kills then.

  Then a second worker is started.
- **Result.** Both cases behaved as designed:
  - After the kill, the job was still `running` and still locked by the dead worker.
  - The second worker logged `re-queued stale jobs` and ran the job again. The job ended `succeeded` with
    `attempts = 1`.
  - There was exactly one candidate model, the backtest summary named it, and there was exactly one
    `backtest.completed` audit entry.
  - In the `writing` case, the result transaction was blocked on its first statement (the row lock that fix 1
    added, section 2.3), so it had written nothing when it was killed, and no candidate row survived. This case
    shows that a kill at that point loses nothing. It does not exercise a kill after the inserts have started.
  - The time from the kill to the job's success was 8.0 s (`computing`) and 9.2 s (`writing`) with the test
    settings (`pytest tests/reliability/test_rel_worker_crash.py -s`, load 3.19 / 2.82 / 2.97). For production
    settings, see section 6.
- **Evidence.** `test_sigkill_mid_backtest_is_reaped_and_completed_exactly_once[computing|writing]`.

### 2.2 Only the worker process killed: the orphaned child finishes

- **Hypothesis.** A SIGKILL to the worker process alone leaves its spawned child running. That can happen outside
  a container, for example with `kill -9 <pid>`; a container kill takes the whole process group. The orphaned
  child may still commit its result, and the re-run must not commit a second one.
- **Method.** SIGKILL to the worker's pid only, while the backtest runs. The test waits for the orphan to finish
  and exit, then starts a second worker.
- **Result.** The orphaned child committed the backtest result, but nobody recorded the job's outcome, so the job
  stayed `running`. After reaping, the re-run found the backtest finished and returned
  `{"already_finished": true}`. One candidate, one completion audit entry.
- **Evidence.** `test_orphaned_child_finishes_and_the_rerun_does_not_duplicate_the_result`.

### 2.3 Two copies of the same backtest job finish one after the other (defect found and fixed)

- **Hypothesis.** A job can be reaped while its first copy still computes, for example when that worker is cut
  off from the database and its heartbeat writes fail. The copy that finishes second must not write a second
  result.
- **Method.** The first copy runs in a thread and is held inside `compute_backtest`. A second copy runs to
  completion, then the first one is released.
- **Result before the fix.** The second finisher inserted a second candidate model and overwrote the summary. The
  result transaction re-read the backtest without a lock and never checked whether it had already succeeded.
- **Fix.** `services/backtests.py` (`run_backtest_job`): the result transaction locks the backtest row
  (`FOR UPDATE`) and returns `already_finished` if it has already succeeded.
- **Result after the fix.** One candidate. The late copy returns `already_finished`.
- **Evidence.** `test_two_copies_of_a_backtest_job_write_one_candidate`. It fails with the fix reverted.
- **Second defect, found in review (fix 7).** A late copy whose computation fails deterministically still
  overwrote the finished result. That copy can fail because it loaded different demand, or because a family is
  unavailable on its worker. `_mark_failed` set the succeeded backtest to `failed` and replaced its summary with
  the error, and the job failed. The candidate model stayed, but the backtest no longer pointed to it.
  - Fix: `_mark_failed` locks the backtest row and writes nothing if the backtest already succeeded. In that
    case `run_backtest_job` returns `already_finished`.
  - Evidence: `test_a_late_copy_that_fails_does_not_overwrite_the_finished_backtest`. It fails with the fix
    reverted: the late copy raises `BacktestFailedError`.

### 2.4 SIGTERM (graceful stop)

- **Hypothesis.** SIGTERM stops claiming new jobs. After `WORKER_SHUTDOWN_GRACE_SECONDS` the running child is
  killed and its job goes back to the queue without counting an attempt. The process exits with status 0 and
  leaves no process behind.
- **Method.** A real worker runs a 60 s job with a 1 s grace. The test sends SIGTERM to the worker's pid, which is
  what `docker stop` delivers through tini.
- **Result.** The worker exited with status 0 after 1.3 s. The job was `queued` with `attempts = 0` and no
  `locked_by`. No process of the worker's group was left. The log shows `stop requested` and then
  `job released for shutdown`.
- **Evidence.** `test_sigterm_hands_the_running_job_back_and_leaves_no_process`. The in-process test
  `tests/platform/test_worker.py::test_sigterm_stops_the_loop_after_the_current_job` covers a job that finishes
  within the grace.

### 2.5 Job over its time limit

- **Hypothesis.** The child is killed and the job fails with `timeout`, without a retry.
- **Method.** A real worker runs a test job that sleeps 120 s under a 1 s limit.
- **Result.** The job ended `failed` with `timeout: exceeded 1 s wall-clock limit` and `attempts = 1`, even
  though `max_attempts = 3`. The child process was gone.
- **Evidence.** `test_time_limit_kills_the_child_and_fails_the_job_without_retry`.

### 2.6 Database connection loss, outage, timeouts and pool exhaustion

| Injection | Observed | Test |
|---|---|---|
| All idle application connections terminated (`pg_terminate_backend`), the way a database restart ends them | The next request succeeds (200). The pool's pre-ping replaces dead connections when they are checked out. `readyz` is 200 | `test_killed_idle_connections_are_replaced_without_an_error` |
| The request's own backend terminated in the middle of the request | 503 `database_unavailable` with an `X-Request-ID`, and the transaction rolls back. The next request succeeds | `test_connection_lost_during_a_request_is_a_503_and_the_next_request_succeeds` |
| The database refuses connections (`ALLOW_CONNECTIONS false`, backends terminated) | `readyz`, an authenticated read and a sign-in all return 503 `database_unavailable`, within 5 s together. `healthz` stays 200, so liveness probes do not restart the API. After `ALLOW_CONNECTIONS true`, `readyz` is 200 again and the existing session still works, without a restart | `test_a_database_refusing_connections_fails_fast_with_503_and_recovers` |
| A 2 s query under a 200 ms `statement_timeout` | Cancelled in under 2 s, 503 `database_unavailable`. The next request succeeds | `test_statement_and_lock_timeouts_fail_the_request_with_503` |
| The organisation row held by another transaction, with a 200 ms `lock_timeout` | `POST /cycles` gives up in under 2 s with 503 `database_unavailable` and succeeds (202) once the lock is released | same test |
| Connection pool exhausted (`pool_size=1`, `max_overflow=0`, `pool_timeout=0.5 s`) | 503 `database_unavailable` in under 3 s instead of hanging. Succeeds once the connection is returned | `test_an_exhausted_connection_pool_is_a_503_not_a_hang` |

A timeout gets the same code as an outage. Clients cannot tell them apart, and no `Retry-After` header is sent
(section 8).

### 2.7 Worker loop during a database outage (defect found and fixed)

- **Hypothesis.** A worker survives a database outage and resumes when the database comes back.
- **Result before the fix.** An `OperationalError` raised by `claim` or by the reaper escaped `Worker.run_forever`
  and ended the `stockwright worker` process. In compose, `restart: unless-stopped` would bring it back. Run any
  other way, the worker stayed down, so nothing ran the queue or reaped stale jobs.
- **Fix.** `worker/runner.py` (`run_forever`) catches database errors in the loop, logs
  `database unavailable; worker retrying`, and retries with a backoff of `WORKER_POLL_INTERVAL_SECONDS · 2^n`,
  capped at 30 s. If the outcome of a job that already ran cannot be recorded, the job stays `running` until the
  reaper puts it back in the queue (sections 2.1 and 2.2).
- **Evidence.** `test_the_worker_loop_survives_database_errors_and_resumes`. Two failed claims and one failed reap
  are followed by the job succeeding. The test fails with the fix reverted. The runbook entry for a database
  outage (RUNBOOK §9.1) was updated to match.

### 2.8 Disk full

- **Upload (defect found and fixed).** The test makes every write to the upload's temporary file fail with
  `ENOSPC`.
  - Before the fix: an unhandled `OSError`, answered as 500 `internal_error`.
  - Fix: `services/uploads.py` (`store_bytes`) turns any storage `OSError` into 503 `storage_unavailable`.
  - Observed after the fix: the response is 503 `storage_unavailable`. The temporary file was removed and no
    final file exists. No upload row, ingest job or audit entry was written. The same bytes upload normally
    (201) once there is space.
  - Evidence: `test_disk_full_during_an_upload_is_a_clean_503_and_writes_nothing`, which fails with the fix
    reverted.
- **Model artifact during a backtest.** `shutil.copyfile` in the artifact store raises `ENOSPC`.
  - The job failed with `No space left on device` and went back to the queue (`attempts = 1`) for a retry with
    backoff.
  - No model version was written, and no `.incoming-*` staging directory was left behind.
  - Once the retry was due, the backtest succeeded with exactly one model version.
  - Evidence: `test_disk_full_while_storing_a_model_retries_the_backtest_without_partial_results`.
- **Not tested:** PostgreSQL's own volume filling up. That would mean filling the shared container's disk (see
  RUNBOOK §9.14).

### 2.9 Corrupt or missing model artifact

- **Corrupt file.** `tests/product/test_pipeline.py::test_corrupt_champion_artifact_fails_the_forecast_and_keeps_the_champion`
  covers it: the forecast job fails, the champion stays, and a `model.artifact_corrupt` monitoring event is
  recorded.
- **Missing artifact directory.** For example, the artifact volume was not mounted, or a restore ran with
  `--no-artifacts`.
  - The forecast job fails without a retry, with "the champion's artifact failed verification".
  - The champion stays the only model and keeps its stage.
  - A `model.artifact_corrupt` event is the newest monitoring event, and there is no forecast run.
  - Evidence: `test_a_missing_artifact_directory_fails_the_forecast_keeps_the_champion_and_alerts[forecasts]`.
- **Weekly cycle (documentation corrected).** The same missing artifact under a weekly cycle gives a different
  outcome.
  - The cycle job ends `succeeded`: it completes its other steps and reports the failure in
    `result.forecast.error`. The champion is kept and the same alert is recorded.
  - ARCHITECTURE §11 and RUNBOOK §9.8 said the cycle job fails. Both now describe the implemented behaviour.
  - Evidence: `…[cycles]`.

### 2.10 Duplicate and concurrent submissions

Each test holds the first request's transaction open in the test thread and runs the second in another thread.
The second request must either wait for the first one's lock and then see its result, or be absorbed by a unique
constraint.

| Submission | Observed | Test |
|---|---|---|
| The same Stripe webhook delivered twice at once | The second waits on the first one's `billing_events` row, then returns `duplicate`. One event row | `test_simultaneous_duplicate_webhook_deliveries_are_applied_once` |
| The same upload bytes twice at once | The second waits on the unique key and returns the first upload (`created = False`). One upload, one ingest job | `test_simultaneous_identical_uploads_store_one_upload_and_one_ingest_job` |
| Two jobs with one idempotency key at once | The second returns the original job | `test_simultaneous_submissions_with_one_idempotency_key_create_one_job` |
| Two `POST /forecasts` at once (**defect found and fixed**) | Before the fix, both passed the "no active forecast" check and queued two forecast jobs, each metered as usage. Now `request_forecast` locks the organisation row first, as backtests already did: one job, one usage unit | `test_simultaneous_forecast_requests_queue_one_job` |
| Two `POST /cycles` at once (**defect found and fixed**) | Before the fix, two cycles were queued. Now `request_cycle` locks the organisation row: one job, one `cycle.requested` audit entry | `test_simultaneous_cycle_requests_queue_one_job` |

Repeated submissions one after another (not concurrent) are covered by the platform and product suites.

### 2.11 Champion races between two admins

- **Concurrent promotions.** Two admins promote two different challengers at the same moment, over HTTP behind a
  barrier.
  - Both responses are below 500, and exactly one model is champion.
  - The approval that won is the one whose response shows the model as champion. The other was decided against
    the new champion.
  - Writing a second champion straight into the database fails with `UniqueViolation`
    (`uq_model_versions_one_champion_per_org`).
  - Evidence: `test_two_admins_promoting_at_once_leave_exactly_one_champion`.
- **Rollback racing a promotion (defect found and fixed).** Admin A promotes a challenger while admin B rolls back
  the old champion that B's screen still shows.
  - Before the fix: `rollback` checked the model's stage before taking the organisation lock. Once A committed,
    B's request rolled back A's newly promoted model, not the one B named, and restored the old champion.
  - Fix: `services/registry.py` (`rollback`) takes the organisation lock before reading the stage. B now gets 409
    `not_champion`, and A's challenger stays champion.
  - Evidence: `test_a_rollback_racing_a_promotion_never_rolls_back_the_new_champion`, which fails with the fix
    reverted.

### 2.12 Clock skew

| Decision | Clock | Tolerance | Test |
|---|---|---|---|
| Job claim, heartbeat, reaping, retry backoff | database server (`now()` only; the queue statements bind no time from the process) | Skew between workers or API hosts has no effect. A job whose heartbeat is 119 s old (database time) is alive at the 120 s threshold, and one at 121 s is reaped | `test_queue_transitions_take_time_from_the_database_only`, `test_reaping_ignores_the_workers_clock` |
| Rate limits | database server (`clock_timestamp()`) | none needed | `test_the_rate_limiter_uses_the_database_clock` |
| Session expiry | API process clock, both when the session is issued and when it is checked | Skew between API replicas shifts the idle (12 h) and absolute (7 d) expiry by the same amount, so keep the hosts on NTP | not tested (design property) |
| Stripe webhook signature age | API process clock against Stripe's signature time | ±300 s (`STRIPE_WEBHOOK_TOLERANCE_SECONDS`): 299 s accepted, 301 s refused | `test_webhook_signatures_tolerate_five_minutes_of_skew` |
| TOTP codes | API process clock | ±1 step of 30 s: codes 30 s early or late are accepted, 60 s refused | `test_totp_tolerates_one_step_of_skew` |
| Weekly-cycle week boundaries, upload timestamps | worker or API process clock (`utcnow()`) | A skew of minutes matters only within minutes of Monday 00:00 UTC | not tested |

## 3. Backups and restore

The drill (`tests/reliability/backup_drill.py`) runs the real `deploy/backup/backup.sh` and
`deploy/backup/restore.sh`. The PostgreSQL client tools come from the server container (`docker exec`), so their
version matches the server's.

1. It loads the demo with `stockwright seed-demo` into a throwaway source database. The seed uses the bundled
   sample, the families `naive`, `seasonal_naive` and `moving_average`, a backtest, a gated promotion, a forecast
   and a draft proposal.
2. It backs the source up and restores it into a fresh database that holds only the roles (`init.sql`). This runs
   `--repeats` times.
3. It verifies every restore with these checks:
   - the row count and an order-independent content digest of every table;
   - the schema snapshot: columns, constraints, indexes, row-level-security flags, policies, functions and
     grants;
   - the artifact tree;
   - `scripts/db_integrity.sql`;
   - row-level security in action: the runtime role, connecting to the restored database, sees zero rows in
     every tenant table without a tenant binding, and the organisation's rows with it, exactly as on the source.

| Run | Database | Dump / artifacts | Backup (s) | Restore (s) | Checks | Load at start |
|---|---|---|---|---|---|---|
| Demo dataset, `--repeats 3` | 12,211,891 bytes (`pg_database_size`), 9,803 rows: 5,587 order lines, 3,723 demand weeks, 336 forecast values, 42 products, 42 proposal lines, 6 quarantined rows | 340,714 / 106,404 bytes (10 artifact files) | 1.73, 0.27, 0.35 | 0.28, 0.33, 0.34 | all identical; integrity check passed with no warnings; row-level security identical | 2.56 / 2.67 / 2.95 |
| Demo plus 500,000 synthetic order lines, `--repeats 2 --extra-order-lines 500000` | 162,191,027 bytes, 509,804 rows | 27,857,333 / 106,394 bytes | 2.78, 1.60 | 1.98, 2.00 | all identical; integrity check passed | 2.37 / 2.60 / 2.91 (3.34 at the end) |

The first backup of each run includes `docker exec` warm-up. Seeding the demo took 3.30 s.
`tests/ops/test_backup_restore.py` covers the scripts' refusals (tampered archives, non-empty targets, an
unreachable database) and retention.

Other parts of a restore, measured with three runs each on an already migrated database (load 3.35 / 2.83 /
2.98):

- `stockwright migrate` at head: 1.19, 1.02, 1.01 s;
- `stockwright api`, from start to the first `readyz` 200 on 127.0.0.1:8120: 1.03, 1.02, 1.00 s.

## 4. Database integrity

### 4.1 Migration round trips

- **Empty database.**
  - The test downgrades a freshly migrated database to `base`, then upgrades one revision at a time,
    snapshotting the schema at each step.
  - It then downgrades one revision at a time. At every step the schema must equal the snapshot taken at the same
    revision on the way up.
  - Finally it upgrades to head again. The schema snapshot covers columns, constraints, indexes,
    row-level-security flags and owners, policies, functions with their `SECURITY DEFINER` flag and ACL,
    table grants, and extensions.
  - Every revision (`0001_initial`, `0002_demo_dataset`, `0003_retention`, `0004_order_line_bounds`) round-trips to an identical schema.
  - Evidence: `test_every_revision_downgrades_and_upgrades_to_an_identical_schema`.
- **Populated database.**
  - The test seeds a database through the API: uploads with one quarantined row, supply settings, an API key, a
    backtest, a promotion, a forecast, a proposal and a weekly cycle. Every tenant table except `monitor_points`
    holds rows; that table needs weeks of scored forecasts.
  - It downgrades to `0001_initial` and upgrades to head.
  - Every table's row count and content digest are identical, and the schema snapshot is identical.
  - The one loss is by design: `organizations.demo_dataset` belongs to `0002`, so its values are gone (NULL)
    after the round trip. A demo organisation then stops replaying weeks until `seed-demo` marks it again.
  - Downgrading below `0001` drops every table, so that step destroys data by definition. Migrations are
    forward-only in operations: restoring the pre-release backup is the rollback (RUNBOOK §5 and §10).
  - The integrity check passes afterwards.
  - Evidence: `test_a_populated_database_keeps_its_data_through_downgrade_and_upgrade`.

### 4.2 Schema drift (defect found and fixed)

Alembic's autogenerate comparison of the ORM metadata against a migrated database, with type and server-default
comparison enabled, reported `remove_column organizations.demo_dataset`. Migration `0002` adds that column, but
the ORM model did not declare it (`services/demo.py` reaches it through a separate Core table). So an
autogenerated revision would have dropped the column.

- **Fix.** `models/platform.py` declares `Organization.demo_dataset` and its CHECK
  `ck_organizations_demo_dataset_format`.
- **After the fix.** The comparison is empty, and the names of every primary key, unique, foreign key, CHECK
  constraint and index match between the ORM and the database.
- **Evidence.** `test_orm_metadata_matches_the_migrated_schema`.

### 4.3 Constraint audit against ARCHITECTURE §4

`test_constraints_match_the_architecture` reads the catalog and asserts the following:

- Every table has a primary key.
- Every tenant table cascades from `organizations`. The audit log has no foreign keys.
- Each of the 9 acting-user references is `ON DELETE SET NULL`. The 4 references owned by a user (memberships,
  recovery codes, sessions, one-time tokens) cascade.
- `backtests.job_id` and `forecast_runs.job_id` are `SET NULL`.
- The 10 composite `(org_id, …)` references between tenant tables match ARCHITECTURE §4.2, including their
  delete rules. No other foreign key exists.
- The 5 partial unique indexes have exactly the documented predicates: one champion per organisation, one
  running heavy job per organisation, one pending invitation per address, and one backtest and one forecast run
  per job.
- At least 15 enum CHECK constraints exist.

`tests/platform/test_schema.py` covers forced row-level security and the policy on all 15 tenant tables, and the
runtime role's privileges. The integrity check below re-checks both on a live database.

### 4.4 The integrity check (`scripts/db_integrity.sql`)

This is a read-only psql script, run as the superuser. It refuses any other role, because the tenant tables'
forced row-level security would hide every tenant row from it. It prints one line per check and ends in an error
(psql exit status 3 under `ON_ERROR_STOP`) if any check fails. The runbook runs it after every restore and in the
monthly restore test (RUNBOOK §8 step 6 and §6).

| Check | Severity | Catches |
|---|---|---|
| `schema.migrated`, `schema.primary_keys`, `schema.table_owner` | FAIL | an unmigrated database, a table without a primary key, a table not owned by `stockwright_owner` |
| `schema.tenant_rls`, `schema.tenant_policy`, `schema.platform_rls` | FAIL | a tenant table without ENABLE + FORCE row-level security or without exactly the `tenant_isolation` policy (checked by its expression); row-level security on a platform table |
| `schema.constraints_validated`, `schema.indexes_valid` | FAIL | `NOT VALID` constraints; indexes left invalid by an interrupted `CREATE INDEX CONCURRENTLY` |
| `roles.runtime_unprivileged`, `roles.audit_append_only` | FAIL | a runtime role with superuser, BYPASSRLS, CREATEROLE or CREATEDB; UPDATE, DELETE or TRUNCATE on `audit_log` granted to the application |
| `models.one_champion`, `models.backtest_reference`, `backtests.candidate_reference`, `backtests.one_candidate` | FAIL | references held in JSON that no foreign key protects, and a job written twice (section 2.3) |
| `backtests.unfinished_without_job`, `jobs.running_unlocked`, `jobs.payload_reference` | FAIL | work that can never finish, or that the reaper cannot recover |
| `orgs.owner`, `users.deleted_sessions` | FAIL | a live organisation without an owner; live sessions of deleted accounts |
| `jobs.stale_heartbeat`, `jobs.overdue`, `uploads.stalled`, `orgs.deletion_pending` | WARN | no worker running or reaping, missing handlers, an ingest without a job, an organisation deletion stuck for more than a day |

There are 23 checks in all. On a freshly migrated database, psql through `docker exec` ran them in 0.10 s and
exited 0. After `ALTER TABLE products NO FORCE ROW LEVEL SECURITY` it printed
`FAIL schema.tenant_rls (1 rows)` and exited 3. The test suite also checks it:

- `test_the_integrity_check_passes_on_a_populated_database`;
- `test_the_integrity_check_names_each_injected_defect`, where 9 injected defects give exactly the 9 named
  failures and psql exits 3;
- `test_the_integrity_check_refuses_a_role_subject_to_row_level_security`.

## 5. Failure modes against ARCHITECTURE §11

| §11 failure | Designed behaviour | Observed | Evidence |
|---|---|---|---|
| DB unavailable | `readyz` 503; requests 503 `database_unavailable`; pre-ping, bounded timeouts | As designed, with recovery and no restart (2.6). The worker used to exit on database errors; it now stays up and backs off (2.7, fixed) | `test_rel_database_outage.py` |
| Worker crash mid-job | heartbeat expiry → reaper re-queues with backoff; idempotent handlers | As designed for SIGKILL while computing and while writing; one result (2.1). The orphaned-child case is also handled (2.2). A late duplicate write was possible before the fix (2.3) | `test_rel_worker_crash.py`, `test_rel_concurrency.py` |
| Job reaped while its worker is still alive | heartbeat sees the lost lock → child killed, nothing recorded | Covered by the platform suite | `tests/platform/test_worker.py::test_a_job_reaped_while_running_is_stopped_in_its_old_worker` |
| Transient DB error during a heartbeat | logged, retried on the next tick | Covered by the platform suite | `tests/platform/test_worker.py::test_heartbeat_survives_a_transient_database_error` |
| Job exceeds time limit | child killed, `failed` with `timeout`, no retry | As designed, with a real worker process (2.5) | `test_time_limit_kills_the_child_and_fails_the_job_without_retry` |
| Foundation model missing | family reported `unavailable` | Covered by the ML suite (not injected here) | `tests/ml/test_models.py::test_chronos_reports_missing_weights_as_unavailable`, `tests/ml/test_backtest.py::test_unavailable_models_are_reported_not_dropped_silently` |
| Corrupt artifact | forecast fails, champion stays, `model.artifact_corrupt` event; 409 `artifact_corrupt` on backtest detail | As designed for a corrupt file and for a missing directory. The weekly cycle succeeds with `forecast.error`; §11 now says so (2.9) | `test_rel_storage.py`, `tests/product/test_pipeline.py`, `tests/product/test_regressions.py` |
| Coverage breach after go-live | automatic rollback, audit entries, e-mails | Covered by the product suite (not injected here) | `tests/product/test_pipeline.py::test_backtest_promotion_forecast_orders_and_breach_rollback` |
| Duplicate webhook / upload / job submit | idempotency keys | As designed for webhooks, uploads and idempotency keys under true concurrency. Forecast and cycle requests could each queue two jobs (fixed, 2.10) | `test_rel_concurrency.py` |
| Late or out-of-order Stripe event | ignored if older than `last_event_at` | Covered by the platform suite | `tests/platform/test_billing.py::test_subscription_lifecycle_and_ordering` |
| Second Checkout while subscribed | 409 `subscription_exists` | Covered by the platform suite | `tests/platform/test_billing.py::test_checkout_is_refused_while_a_subscription_is_live` |
| Stripe not configured | 503 `billing_unavailable` | Covered by the platform suite | `tests/platform/test_billing.py::test_billing_endpoints_report_unavailable_without_stripe` |
| *(not in §11)* Disk full | no row: storage failure is a clean error, nothing half written | Upload: 503 `storage_unavailable`, nothing written (fixed). Model artifact: the job is retried, nothing written (2.8) | `test_rel_storage.py` |
| *(not in §11)* Statement or lock timeout, pool exhaustion | no row | 503 `database_unavailable` fast, then recovery (2.6) | `test_rel_database_outage.py` |
| *(not in §11)* SIGTERM | §6 `Released` | As designed (2.4) | `test_sigterm_hands_the_running_job_back_and_leaves_no_process` |
| *(not in §11)* Two admins promote or roll back at once | one champion (partial unique index) | One champion. A rollback could hit the newly promoted model (fixed, 2.11) | `test_rel_concurrency.py` |

## 6. Recovery objectives

These statements are grounded in the measurements above and in the configured defaults. They are not a
measured production SLA.

- **RPO (data loss on losing the database host): up to 24 hours.**
  - RUNBOOK §6 schedules one `make backup` a night (cron `15 2 * * *`).
  - There is no WAL archiving and no streaming replica, so everything written since the last backup is lost.
  - Uploads, model artifacts and exports live in the artifact volume, which is archived in the same backup run,
    so database and files are restored to the same point.
  - A shorter RPO needs either more frequent `make backup` runs (cheap at this size: under 3 s for a 162 MB
    database, section 3) or WAL archiving / point-in-time recovery, which is not built.
- **RTO (back in service on a host with Docker and the backup at hand): minutes, dominated by the operator's
  steps.**
  - Measured machine time: restoring the database takes 0.3 s for the demo and 2.0 s for a 162 MB database with
    a 28 MB dump. Migrating takes about 1 s and API readiness about 1 s.
  - The rest of RUNBOOK §8 is human work: stopping writers, setting the old database aside, choosing the backup,
    verifying, re-applying deletions made after the backup, and running the integrity check.
  - The restore time grew from 0.3 s to 2.0 s when the database grew about 13× (12 MB to 162 MB). Scaling that
    linearly to larger databases is an assumption, not a measurement.
- **Recovery of an interrupted job (a worker crash).** This bound is derived from the defaults (heartbeat 15 s,
  stale threshold 120 s, maintenance every 60 s, first retry after 30 s, poll 1 s), not measured.
  - Detection: the last heartbeat is at most 15 s old when the worker dies. The job is reaped between 105 s and
    180 s after the crash, at the first maintenance tick after its heartbeat turns 120 s old.
  - Reaping needs an idle worker. A worker runs maintenance between jobs only (`Worker.run_forever`), so a worker
    busy with a long job reaps only after that job ends. Compose restarts the crashed worker
    (`restart: unless-stopped`), and the restarted worker reaps while it is idle.
  - Restart: about 31 s after reaping (the 30 s backoff and the 1 s poll).
  - Bound: if a worker is idle, a job restarts at most about 211 s after the crash, then needs its own run time.
    If every live worker is busy, add the remaining run time of their current jobs, up to the job kind's time
    limit.
  - With the test settings, the same path took 8.0 to 9.2 s end to end (2.1).

## 7. Defects found and fixed

Each fix has a regression test that fails with the fix reverted. This was checked by reverting the fixes
temporarily: fixes 1, 4 and 5 together, and fixes 2, 3, 6 and 7 one at a time. Every listed test failed while
its fix was reverted and passes with the fix in place. The review repeated these reverts in a scratch copy of
`src/` (selected with `PYTHONPATH`) and got the same results: 4 failed and 4 passed for fixes 1, 4 and 5
together, and one failure for each of 2, 3, 6 and 7.

| # | Area | Defect | Fix | Regression test |
|---|---|---|---|---|
| 1 | `services/backtests.py` | A late second copy of a backtest job wrote a second candidate and overwrote the summary | lock the backtest row in the result transaction; return `already_finished` if it succeeded | `test_two_copies_of_a_backtest_job_write_one_candidate` |
| 2 | `worker/runner.py` | A database error ended the worker process | catch database errors in `run_forever`; capped exponential backoff | `test_the_worker_loop_survives_database_errors_and_resumes` |
| 3 | `services/uploads.py` | A full disk during upload returned 500 `internal_error` | 503 `storage_unavailable`, no partial file | `test_disk_full_during_an_upload_is_a_clean_503_and_writes_nothing` |
| 4 | `services/forecasting.py`, `services/cycles.py` | Simultaneous forecast or cycle requests queued two jobs (and metered two forecasts) | lock the organisation row before the "already active" check | `test_simultaneous_forecast_requests_queue_one_job`, `test_simultaneous_cycle_requests_queue_one_job` |
| 5 | `services/registry.py` | A rollback racing a promotion rolled back the newly promoted model | lock the organisation before reading the model's stage | `test_a_rollback_racing_a_promotion_never_rolls_back_the_new_champion` |
| 6 | `models/platform.py` | ORM drift: `organizations.demo_dataset` missing from the model (autogenerate would drop it) | declare the column and its CHECK | `test_orm_metadata_matches_the_migrated_schema` |
| 7 | `services/backtests.py` | Found in review: a late copy whose computation failed overwrote the succeeded backtest with `failed` | `_mark_failed` locks the row and skips a succeeded backtest; the copy returns `already_finished` | `test_a_late_copy_that_fails_does_not_overwrite_the_finished_backtest` |

## 8. Known gaps

- **No point-in-time recovery.** The RPO is the backup interval (24 h by default). WAL archiving is not
  configured.
- **Half-open connections are not bounded on the client side.** `connect_timeout` bounds only new connections,
  and `statement_timeout` is enforced by the server. If the network silently drops packets in the middle of a
  query, the client waits for the operating system's TCP timeout, because no client-side socket timeout or TCP
  keepalive is configured. Not tested: it needs packet-level fault injection, which was out of scope on a shared
  machine.
- **Timeouts and outages share one error code.** A statement or lock timeout returns 503 `database_unavailable`,
  the same as an outage, without `Retry-After`. Clients and dashboards cannot tell a slow query from a dead
  database.
- **Orphaned job children.** A worker killed on its own (not its process group) leaves its child running until
  the job ends. The child's result is not duplicated (section 2.2), but it uses CPU, and for a heavy job it runs
  beside the re-queued copy. Containers kill the whole group; bare-metal deployments should run the worker under
  a supervisor that does the same (for example systemd's default `KillMode=control-group`).
- **A worker cut off from the database keeps computing.** Its heartbeat writes fail and are retried, so the job
  is reaped after 120 s and may be re-run elsewhere while the first copy still computes. Since fix 1, only the
  first result is kept.
- **Not exercised:** PostgreSQL's own disk filling up, a failover to a replica (none is deployed), the
  `docker compose` stack itself (no compose plugin on the test machine; the drill ran the backup scripts
  directly, as `tests/ops/test_backup_restore.py` does), and multi-host clock skew (section 2.12 is about which
  clock each decision uses).
- **Single machine.** The concurrency tests make races deterministic with two sessions in one process, and the
  crash tests run worker processes on one host. Neither is a substitute for load testing several API and worker
  replicas.
