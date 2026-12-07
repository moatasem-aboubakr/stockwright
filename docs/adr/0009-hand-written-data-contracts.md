# ADR-0009: Hand-written data contracts instead of a schema library

Status: accepted (2026-12-07)

## Context
Ingest has to:
- reject malformed files;
- quarantine individual bad rows with a reason a merchant understands;
- catch semantic faults no schema expresses: a batch in the wrong unit, duplicated invoices from a re-export,
  a shifted date column.

## Decision
A small, explicit validator module with a closed set of reason codes, vectorised pandas checks, and an optional
reference built from the tenant's existing history.

## Alternatives considered
pandera or Great Expectations. Both cover schema and range checks well, but the semantic checks would still be
custom code, and the extra dependency (and, for GX, a configuration framework) would buy little.

## Consequences
About a few hundred lines of code that are fully tested, including one test per pre-registered fault type.
