# ADR-0007: CSV template and ingest API as the integration path; connectors deferred

Status: accepted (2026-12-07)

## Context
POS and e-commerce connectors (Shopify, Square, WooCommerce) each need OAuth app review, token storage, webhooks
and ongoing maintenance. They add reach but no decision quality.

## Decision
- A documented CSV template (`order_id, sku, ordered_at, quantity, unit_price[, customer_id]`) that any export can
  be mapped to.
- An API-key ingest endpoint for scripts.

## Future connector design
- An OAuth flow per platform with the minimum read scopes (orders, products, inventory).
- Tokens encrypted with the same AES-GCM key management as MFA secrets.
- An incremental sync job per tenant writing through the same data contracts, plus webhook signature checks.

## Consequences
Onboarding takes one manual export. The data contract is the single entry point for all data, so connector work
later does not touch the ML pipeline.
