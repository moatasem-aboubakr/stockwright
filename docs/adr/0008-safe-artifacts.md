# ADR-0008: Content-addressed artifacts in safe formats; no pickle

Status: accepted (2026-12-07)

## Context
Loading a pickled model executes arbitrary code. Model files are written by workers and read by other workers.
A tampered or swapped file must not execute code or silently change forecasts.

## Decision
- Fitted models are stored as LightGBM model text, JSON (parameters, calibrators, metadata) and parquet only.
- Each model directory is stored under its SHA-256 with a manifest, verified on every load.
- Registry rows reference the digest, the training-data hash and the code version.
- Foundation-model weights are loaded from a configured local directory as safetensors with the Hub offline.

## Consequences
Rollback is a pointer change to a previous digest. Artifacts are reproducible and auditable. Some libraries'
convenient `save()` methods (pickle-based) cannot be used, so the statistical models store their parameters as
JSON or are refit from data (they fit in milliseconds).
