# Architecture decision records

| ADR | Decision |
|---|---|
| [0001](0001-modular-monolith-postgres-queue.md) | Modular monolith with a PostgreSQL-backed job queue |
| [0002](0002-row-level-security.md) | Tenant isolation with PostgreSQL row-level security (refined by 0012) |
| [0003](0003-server-side-sessions.md) | Opaque server-side sessions instead of JWTs |
| [0004](0004-model-ladder.md) | A model ladder from naive baselines to a zero-shot foundation model; no LLM |
| [0005](0005-conformal-calibration-layer.md) | Calibration as a separate conformal layer, binned by demand class and horizon (amended: scale-normalised, winsorised residuals) |
| [0006](0006-promotion-gate.md) | Model promotion via a block-bootstrap gate with alpha spending plus human approval (refined by 0013) |
| [0007](0007-csv-and-api-ingest.md) | CSV template and ingest API as the integration path; connectors deferred |
| [0008](0008-safe-artifacts.md) | Content-addressed artifacts in safe formats; no pickle |
| [0009](0009-hand-written-data-contracts.md) | Hand-written data contracts instead of a schema library |
| [0010](0010-offline-experiments-on-kaggle.md) | Full-scale experiments run as Kaggle kernels; in-product compute bounded by plan quotas (amended: the reported run ran locally) |
| [0011](0011-spa-with-generated-types.md) | React SPA with OpenAPI-generated types and hand-built SVG charts |
| [0012](0012-schema-level-tenant-integrity.md) | Schema-level tenant integrity: composite tenant foreign keys and a NULL-safe RLS policy |
| [0013](0013-studentised-block-bootstrap-gate.md) | Studentised moving-block bootstrap for the promotion gate; looks numbered from 1 |
