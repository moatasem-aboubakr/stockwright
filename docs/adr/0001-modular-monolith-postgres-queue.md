# ADR-0001: Modular monolith with a PostgreSQL-backed job queue

Status: accepted (2026-12-07)

## Context
The product runs two kinds of work. Interactive requests are short. Batch jobs (ingest, backtest, forecast, weekly
cycle) are CPU-bound, each on one tenant's data, and take seconds to minutes. Expected scale is hundreds of tenants,
not millions of requests per second. One small team operates it.

## Decision
- One Python package with two entry points, `stockwright api` and `stockwright worker`, and one PostgreSQL database.
- Jobs are rows in a `jobs` table, claimed with `FOR UPDATE SKIP LOCKED` and kept alive by heartbeats. A reaper
  requeues jobs from crashed workers. Retries use exponential backoff. Each job kind has a timeout enforced in a
  child process.

## Alternatives considered
- **Celery or RQ with Redis.** Adds a second stateful service and a second source of truth for job state. Postgres
  already gives transactional enqueue, so a job is created in the same transaction as the record that needs it.
- **Microservices** (separate ingest, ML and auth services). Network boundaries with no independent scaling need,
  and harder local development and testing.

## Consequences
- Enqueueing is atomic with business writes, which removes the dual-write problem.
- Throughput is bounded by Postgres row locking, which is far above the expected job rate (jobs/minute, not
  jobs/millisecond).
- Workers scale horizontally by starting more processes. A per-org "one heavy job at a time" rule keeps fairness.
