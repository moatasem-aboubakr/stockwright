/**
 * Query keys for the product screens. Everything starts with ["org", orgId] (see api/queryKeys.ts), so
 * switching or leaving an organisation drops all of it at once.
 */
export const productKeys = {
  uploads: (orgId: string) => ["org", orgId, "uploads"] as const,
  uploadOverview: (orgId: string) => ["org", orgId, "uploads", "overview"] as const,
  uploadList: (orgId: string, offset: number) => ["org", orgId, "uploads", "list", offset] as const,
  upload: (orgId: string, uploadId: string) => ["org", orgId, "uploads", "one", uploadId] as const,
  quarantine: (orgId: string, uploadId: string, reason: string | null, offset: number) =>
    ["org", orgId, "uploads", "quarantine", uploadId, reason, offset] as const,
  catalog: (orgId: string) => ["org", orgId, "catalog"] as const,
  catalogList: (
    orgId: string,
    params: { q: string; cls: string | null; sort: string; offset: number; limit: number },
  ) => ["org", orgId, "catalog", "list", params] as const,
  catalogSku: (orgId: string, sku: string) => ["org", orgId, "catalog", "sku", sku] as const,
  supply: (orgId: string) => ["org", orgId, "supply"] as const,
  backtests: (orgId: string) => ["org", orgId, "backtests"] as const,
  backtestList: (orgId: string, offset: number) =>
    ["org", orgId, "backtests", "list", offset] as const,
  backtest: (orgId: string, backtestId: string) =>
    ["org", orgId, "backtests", "one", backtestId] as const,
  backtestSku: (orgId: string, backtestId: string, sku: string) =>
    ["org", orgId, "backtests", "sku", backtestId, sku] as const,
  forecasts: (orgId: string) => ["org", orgId, "forecasts"] as const,
  latestForecast: (orgId: string, q: string, offset: number) =>
    ["org", orgId, "forecasts", "latest", q, offset] as const,
  fan: (orgId: string, runId: string, sku: string) =>
    ["org", orgId, "forecasts", "fan", runId, sku] as const,
  proposals: (orgId: string) => ["org", orgId, "proposals"] as const,
  proposalList: (orgId: string, status: string | null, offset: number) =>
    ["org", orgId, "proposals", "list", status, offset] as const,
  proposal: (orgId: string, proposalId: string) =>
    ["org", orgId, "proposals", "one", proposalId] as const,
  models: (orgId: string) => ["org", orgId, "models"] as const,
  modelList: (orgId: string) => ["org", orgId, "models", "list"] as const,
  gateDecisions: (orgId: string) => ["org", orgId, "models", "gate-decisions"] as const,
  /** Outside "models" on purpose: refreshing the registry after a decision must not re-run the preview. */
  gatePreview: (orgId: string, modelId: string) => ["org", orgId, "gate-preview", modelId] as const,
  /** Every monitoring view of the organisation (any model version). */
  monitoringAll: (orgId: string) => ["org", orgId, "monitoring"] as const,
  monitoring: (orgId: string, modelVersionId: string | null) =>
    ["org", orgId, "monitoring", modelVersionId] as const,
};
