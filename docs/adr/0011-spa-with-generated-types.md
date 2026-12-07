# ADR-0011: React SPA with OpenAPI-generated types and hand-built SVG charts

Status: accepted (2026-12-07)

## Context
The UI is a workflow tool (tables, forms, a few precise charts: fan charts, coverage over time, a fill-rate versus
inventory frontier). The API contract must not drift silently from the client.

## Decision
- React and TypeScript (strict) built with Vite and served as static files from the API origin.
- Types are generated from the FastAPI OpenAPI document (`openapi-typescript`) and used through `openapi-fetch`.
- Charts are small SVG components on `d3-scale` and `d3-shape`.
- Styling is a single design-token CSS file plus component CSS.

## Alternatives considered
- **Server-rendered templates.** Weaker for interactive tables and charts. The author's previous project already
  demonstrates that approach.
- **A component kit or chart library.** Larger bundle and a generic look, with less control over chart semantics.

## Consequences
A small bundle and a coherent visual language. A type error appears in CI when the API changes.
