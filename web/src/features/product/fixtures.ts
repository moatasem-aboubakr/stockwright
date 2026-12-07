/**
 * API payload builders shaped like the server's schemas (small synthetic values), shared by the unit
 * tests (testing.ts) and the end-to-end specs. No test-runner imports here.
 */
import type { JobView } from "../../api/types";
import { USER_ID } from "../../test/fixtures";
import type {
  BacktestSummary,
  BacktestView,
  CatalogItem,
  CatalogSku,
  FanChartData,
  GateDecision,
  GatePreviewResult,
  LatestForecast,
  ModelView,
  MonitoringView,
  ProposalDetail,
  ProposalLine,
  SupplySettings,
  UploadView,
} from "./types";

export const OTHER_USER = "bbbbbbbb-bbbb-4bbb-8bbb-bbbbbbbbbbbb";
export const UPLOAD_ID = "c0000000-0000-4000-8000-000000000001";
export const JOB_ID = "d0000000-0000-4000-8000-000000000001";
export const BACKTEST_ID = "e0000000-0000-4000-8000-000000000001";
export const RUN_ID = "f0000000-0000-4000-8000-000000000001";
export const PROPOSAL_ID = "a1000000-0000-4000-8000-000000000001";
export const MODEL_CHAMPION = "a2000000-0000-4000-8000-000000000001";
export const MODEL_CANDIDATE = "a2000000-0000-4000-8000-000000000002";
export const MODEL_OLD = "a2000000-0000-4000-8000-000000000003";

export const MEMBERS = [
  {
    user_id: USER_ID,
    display_name: "Sam Rivera",
    email: "sam@example.test",
    role: "owner",
    joined_at: "2026-11-01T09:00:00Z",
  },
  {
    user_id: OTHER_USER,
    display_name: "Lee Chen",
    email: "lee@example.test",
    role: "admin",
    joined_at: "2026-11-02T09:00:00Z",
  },
];

export function page<T>(items: T[], total = items.length, offset = 0, limit = 50) {
  return { items, total, offset, limit };
}

export function job(overrides: Partial<JobView> = {}): JobView {
  return {
    id: JOB_ID,
    kind: "backtest",
    status: "queued",
    attempts: 0,
    max_attempts: 3,
    created_at: "2026-12-07T09:00:00Z",
    started_at: null,
    finished_at: null,
    error: null,
    result: null,
    ...overrides,
  };
}

export function upload(overrides: Partial<UploadView> = {}): UploadView {
  return {
    id: UPLOAD_ID,
    kind: "orders",
    filename: "orders-2026.csv",
    sha256: "9f86d081884c7d659a2feaa0c55ad015a3bf4f1b2b0b822cd15d6c15b0f00a08",
    size_bytes: 52_000,
    status: "accepted",
    rows_total: 120,
    rows_accepted: 112,
    rows_quarantined: 8,
    report: {
      rows_total: 120,
      rows_accepted: 112,
      rows_quarantined: 8,
      rejected: false,
      quarantine_reasons: { duplicate_line: 5, bad_date: 3 },
      flagged_reasons: { quantity_outlier: 2 },
      errors: [],
      warnings: [],
      quarantine_rows_stored: 8,
      skus_created: 4,
    },
    created_at: "2026-12-07T09:00:00Z",
    updated_at: "2026-12-07T09:01:00Z",
    job_id: JOB_ID,
    ...overrides,
  };
}

export function supply(overrides: Partial<SupplySettings> = {}): SupplySettings {
  return {
    review_period_weeks: 1,
    service_level: 0.95,
    holding_cost_rate: 0.25,
    default_lead_time_mean_weeks: 2,
    default_lead_time_cv: 0.3,
    budget_cap: null,
    currency: "EUR",
    rule_cover_weeks: 4,
    rule_lookback_weeks: 8,
    updated_at: null,
    ...overrides,
  };
}

const WEEKS = ["2026-10-05", "2026-10-12", "2026-10-19", "2026-10-26", "2026-11-02", "2026-11-09"];

export function catalogItem(overrides: Partial<CatalogItem> = {}): CatalogItem {
  return {
    sku: "MUG-BLUE",
    description: "Blue enamel mug",
    active: true,
    unit_cost: 3.2,
    unit_price: 7.5,
    moq: 6,
    case_pack: 6,
    lead_time_mean_weeks: 2,
    lead_time_cv: 0.25,
    weeks: 60,
    nonzero_weeks: 48,
    total_units: 610,
    first_week: "2025-09-01",
    last_sale_week: "2026-11-09",
    mean_recent: 11.5,
    adi: 1.25,
    cv2: 0.31,
    cls: "smooth",
    quarantined_rows: 0,
    inventory_as_of: "2026-11-15",
    on_hand: 14,
    on_order: 6,
    quality_flags: [],
    ...overrides,
  };
}

export function catalogSku(overrides: Partial<CatalogSku> = {}): CatalogSku {
  return {
    ...catalogItem(),
    history: WEEKS.map((week, i) => ({
      week,
      quantity: [12, 9, 0, 14, 11, 10][i] ?? 0,
      mean_price: 7.5,
      closed: i === 2,
    })),
    inventory: [{ as_of: "2026-11-15", on_hand: 14, on_order: 6 }],
    ...overrides,
  };
}

const interval = (
  estimate: number | null,
  lo: number | null,
  hi: number | null,
  confidence = 0.95,
) => ({
  estimate,
  ci_low: lo,
  ci_high: hi,
  confidence,
});

export function backtestSummary(overrides: Partial<BacktestSummary> = {}): BacktestSummary {
  return {
    protocol: { families: ["moving_average", "ets"], scored_origins: 12, warmup_origins: 4 },
    data: {
      skus: 42,
      skus_excluded: 3,
      excluded_reasons: { short_history: 2, too_few_sales: 1 },
      panel_start: "2024-12-09",
      panel_end: "2026-11-30",
      weeks: 104,
      origins: ["2026-05-18", "2026-05-25", "2026-06-01", "2026-06-08", "2026-06-15", "2026-06-22"],
      scored_origins: ["2026-06-15", "2026-06-22"],
      horizon: 8,
      selection_origins: ["2026-06-01", "2026-06-08"],
      evaluation_origins: ["2026-06-15", "2026-06-22"],
      selection_cutoff: "2026-06-15",
    },
    headline: {
      best_model: "moving_average",
      calibration: "mondrian",
      benchmark: "seasonal_naive",
      sql: interval(0.61, 0.55, 0.68),
      skill_vs_benchmark: interval(0.12, 0.05, 0.19),
      relative_skill: 0.164,
      coverage_80: interval(0.79, 0.76, 0.82),
      coverage_95: interval(0.94, 0.92, 0.96),
      coverage_80_uncalibrated: 0.71,
      coverage_95_uncalibrated: 0.88,
    },
    families: [
      {
        model: "moving_average",
        family: "moving_average",
        role: "candidate",
        sql: 0.61,
        wql: 0.42,
        mase: 0.9,
        scaled_crps: 0.5,
        coverage_80: 0.79,
        coverage_95: 0.94,
        coverage_80_uncalibrated: 0.71,
        coverage_95_uncalibrated: 0.88,
        n_skus: 42,
        fit_seconds: 1.2,
        predict_seconds: 0.3,
        selection_sql: 0.58,
      },
      {
        model: "seasonal_naive",
        family: "seasonal_naive",
        role: "benchmark",
        sql: 0.73,
        wql: 0.5,
        mase: 1.1,
        scaled_crps: 0.6,
        coverage_80: 0.77,
        coverage_95: 0.93,
        coverage_80_uncalibrated: 0.6,
        coverage_95_uncalibrated: 0.8,
        n_skus: 42,
        fit_seconds: 0.1,
        predict_seconds: 0.1,
      },
    ],
    per_class: [
      {
        cls: "smooth",
        n_skus: 20,
        sql: { moving_average: 0.5, seasonal_naive: 0.6 },
        coverage_80: 0.8,
        coverage_95: 0.95,
      },
      {
        cls: "lumpy",
        n_skus: 22,
        sql: { moving_average: 0.7, seasonal_naive: 0.85 },
        coverage_80: 0.78,
        coverage_95: 0.93,
      },
    ],
    decision: {
      skus: 40,
      weeks: 12,
      merchant_cover_weeks: 4,
      merchant_lookback_weeks: 8,
      target_service_level: 0.95,
      review_period_weeks: 1,
      fill_rate_at_matched_inventory: {
        policy: 0.961,
        rule: 0.923,
        difference: interval(0.038, 0.012, 0.06),
      },
      inventory_at_matched_fill: {
        policy: 10.2,
        rule: 12.5,
        difference: interval(-2.3, -3.4, -1.1),
        relative_change: -0.184,
      },
      policy_frontier: [
        { parameter: 0.8, average_on_hand: 6.1, fill_rate: 0.88, efficient: true },
        { parameter: 0.95, average_on_hand: 10.2, fill_rate: 0.95, efficient: true },
        { parameter: 0.98, average_on_hand: 13.4, fill_rate: 0.975, efficient: true },
      ],
      rule_frontier: [
        { parameter: 2, average_on_hand: 7.0, fill_rate: 0.84, efficient: true },
        { parameter: 4, average_on_hand: 12.5, fill_rate: 0.923, efficient: true },
        { parameter: 6, average_on_hand: 18.0, fill_rate: 0.95, efficient: false },
      ],
      matched: [],
      simulated: true,
      cost_source: { simulated: 5, supplied: 35 },
      lead_time_source: { default: 7, supplied: 33 },
      skipped: {},
      notes: ["unit costs missing for some SKUs are simulated as 60 % of the recent selling price"],
    },
    notes: [],
    unavailable: { chronos2: "no model weights are configured" },
    candidate_model_version_id: MODEL_CANDIDATE,
    champion_model_version_id: null,
    ...overrides,
  };
}

export function backtestView(overrides: Partial<BacktestView> = {}): BacktestView {
  const summary = overrides.summary === undefined ? backtestSummary() : overrides.summary;
  return {
    id: BACKTEST_ID,
    status: "succeeded",
    error: null,
    job_id: JOB_ID,
    config: {},
    headline: summary?.headline ?? null,
    summary,
    created_at: "2026-12-07T09:00:00Z",
    finished_at: "2026-12-07T09:04:00Z",
    ...overrides,
  };
}

export function latestForecast(overrides: Partial<LatestForecast> = {}): LatestForecast {
  return {
    run: {
      id: RUN_ID,
      origin: "2026-11-30",
      model_version_id: MODEL_CHAMPION,
      family: "moving_average",
      created_at: "2026-12-07T09:10:00Z",
      job_id: JOB_ID,
      skus: 2,
    },
    items: [
      {
        sku: "MUG-BLUE",
        recent_weekly_mean: 11.5,
        next_week: { p10: 6, p50: 11, p90: 17 },
        horizon_expected_total: 88,
      },
      {
        sku: "TEA-TIN",
        recent_weekly_mean: 2.1,
        next_week: { p10: 0, p50: 2, p90: 5 },
        horizon_expected_total: 16,
      },
    ],
    total: 2,
    offset: 0,
    limit: 50,
    ...overrides,
  };
}

const LEVELS = [0.01, 0.025, 0.05, 0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8, 0.9, 0.95, 0.975, 0.99];

/** Quantiles of a forecast centred on `median` with spread `scale` (monotone in p). */
export function quantiles(median: number, scale: number, levels: readonly number[] = LEVELS) {
  return Object.fromEntries(
    levels.map((p) => [`${p}`, Math.max(0, median + scale * (p - 0.5) * 4)]),
  );
}

export function fanChart(overrides: Partial<FanChartData> = {}): FanChartData {
  return {
    run_id: RUN_ID,
    sku: "MUG-BLUE",
    origin: "2026-11-30",
    model_version_id: MODEL_CHAMPION,
    family: "moving_average",
    levels: LEVELS,
    forecast: ["2026-12-07", "2026-12-14", "2026-12-21"].map((week, i) => ({
      h: i + 1,
      week,
      quantiles: quantiles(11, 3 + i),
    })),
    history: [
      { week: "2026-11-16", quantity: 12, closed: false },
      { week: "2026-11-23", quantity: 9, closed: false },
      { week: "2026-11-30", quantity: 10, closed: false },
    ],
    actuals: [],
    ...overrides,
  };
}

export function proposalLine(overrides: Partial<ProposalLine> = {}): ProposalLine {
  return {
    sku: "MUG-BLUE",
    quantity: 12,
    order_week: "2026-12-07",
    order_up_to: 30.4,
    inventory_position: 20,
    expected_fill_rate: 0.962,
    expected_cost: 38.4,
    details: {
      order_up_to: 30.4,
      inventory_position: 20,
      on_hand: 14,
      on_order: 6,
      inventory_as_of: "2026-11-15",
      service_level: 0.95,
      review_period_weeks: 1,
      protection_demand: { "0.5": 24, "0.8": 27.5, "0.95": 30.4, "0.99": 33 },
      expected_lead_time_demand: 22,
      expected_cycle_demand: 11,
      extrapolated_beyond_horizon: false,
      lead_time: { mean_weeks: 2, cv: 0.25, source: "product" },
      unit_cost: 3.2,
      unit_price: 7.5,
      cost_source: "supplied",
      expected_fill_rate: 0.962,
      expected_holding_cost: 0.9,
      expected_lost_sales_cost: 1.1,
      order_cost: 38.4,
      rounding: {
        shortfall_units: 10.4,
        moq: 6,
        case_pack: 6,
        after_rounding: 12,
        budget_trimmed: false,
      },
      rule: {
        cover_weeks: 4,
        lookback_weeks: 8,
        order_up_to: 46,
        quantity: 26,
        expected_fill_rate: 0.98,
        order_cost: 83.2,
      },
    },
    ...overrides,
  };
}

export function proposalDetail(overrides: Partial<ProposalDetail> = {}): ProposalDetail {
  return {
    id: PROPOSAL_ID,
    forecast_run_id: RUN_ID,
    status: "draft",
    created_by: OTHER_USER,
    decided_by: null,
    decided_at: null,
    created_at: "2026-12-07T09:20:00Z",
    totals: {
      forecast_origin: "2026-11-30",
      model_version_id: MODEL_CHAMPION,
      order_week: "2026-12-07",
      currency: "EUR",
      service_level: 0.95,
      review_period_weeks: 1,
      budget_cap: 100,
      rule: { cover_weeks: 4, lookback_weeks: 8 },
      lines: 2,
      lines_ordered: 1,
      units: 12,
      order_cost: 38.4,
      budget_binding: false,
      unconstrained_order_cost: 38.4,
      expected_fill_rate: 0.95,
      expected_holding_cost: 1.2,
      expected_lost_sales_cost: 1.5,
      simulated_costs: false,
      rule_comparison: { units: 26, order_cost: 83.2, expected_fill_rate: 0.97 },
      skipped_count: 1,
      skipped_by_reason: { no_inventory_snapshot: 1 },
      skipped: { "TEA-TIN": "no_inventory_snapshot" },
    },
    lines: [
      proposalLine(),
      proposalLine({
        sku: "JUG-RED",
        quantity: 0,
        order_up_to: 8,
        inventory_position: 9,
        expected_cost: 0,
      }),
    ],
    ...overrides,
  };
}

export function model(overrides: Partial<ModelView> = {}): ModelView {
  return {
    id: MODEL_CANDIDATE,
    family: "ets",
    stage: "candidate",
    params: {},
    calibration_variant: "mondrian",
    metrics: {
      sql: 0.58,
      sql_ci: [0.52, 0.64],
      coverage_80: 0.8,
      coverage_95: 0.95,
      skill_vs_benchmark: 0.15,
      relative_skill: 0.2,
      benchmark: "seasonal_naive",
      backtest_id: BACKTEST_ID,
      n_skus: 42,
    },
    data_hash: "abc123",
    code_version: "stockwright 0.1.0",
    artifact_digest: "d1g3st",
    parent_id: MODEL_CHAMPION,
    created_at: "2026-12-07T09:04:00Z",
    promoted_at: null,
    ...overrides,
  };
}

export function gateDecision(overrides: Partial<GateDecision> = {}): GateDecision {
  return {
    id: "a3000000-0000-4000-8000-000000000001",
    champion_id: null,
    challenger_id: MODEL_CHAMPION,
    look: 1,
    statistic: 0.08,
    p_value: 0.001,
    alpha_k: 0.025,
    ci_low: 0.03,
    ci_high: 0.13,
    outcome: "promote",
    approved_by: OTHER_USER,
    created_at: "2026-12-01T09:00:00Z",
    ...overrides,
  };
}

/** What the gate would decide for the candidate against the champion (GET .../gate-preview). */
export function gatePreview(
  outcome: GatePreviewResult["outcome"] = "promote",
  overrides: Partial<GatePreviewResult> = {},
): GatePreviewResult {
  const tested = outcome !== "insufficient_data";
  return {
    model_id: MODEL_CANDIDATE,
    champion_id: MODEL_CHAMPION,
    reference: "champion",
    look: 1,
    statistic: tested ? 0.05 : null,
    p_value: outcome === "promote" ? 0.004 : outcome === "keep" ? 0.2 : null,
    alpha_k: 0.025,
    ci_low: tested ? 0.01 : null,
    ci_high: tested ? 0.09 : null,
    n_origins: tested ? 12 : 0,
    outcome,
    would_promote: outcome === "promote",
    recorded: false,
    ...overrides,
  };
}

export function monitoringView(overrides: Partial<MonitoringView> = {}): MonitoringView {
  const weeks = ["2026-11-02", "2026-11-09", "2026-11-16", "2026-11-23"];
  return {
    champion_id: MODEL_CHAMPION,
    rule: {
      metric: "coverage_80",
      nominal: 0.8,
      window_weeks: 4,
      alpha: 0.01,
      min_observations: 30,
      description:
        "Over the last 4 scored weeks, the 99% upper bound of 80% coverage must not fall below 80%.",
    },
    current: {
      breach: true,
      coverage: 0.62,
      covered: 104,
      n: 168,
      threshold: 0.8,
      upper_bound: 0.71,
      weeks: 4,
      window_end: "2026-11-23",
    },
    series: [
      {
        model_version_id: MODEL_CHAMPION,
        family: "moving_average",
        stage: "champion",
        points: weeks.map((week, i) => ({
          week,
          n: 42,
          coverage80: [0.81, 0.7, 0.55, 0.43][i] ?? null,
          coverage95: [0.95, 0.9, 0.8, 0.7][i] ?? null,
          rolling_coverage80: i === 3 ? 0.62 : null,
          rolling_upper_bound: i === 3 ? 0.71 : null,
          sql: 0.6,
          breach: i === 3,
        })),
      },
    ],
    breaches: [
      {
        model_version_id: MODEL_CHAMPION,
        breach: true,
        coverage: 0.62,
        covered: 104,
        n: 168,
        threshold: 0.8,
        upper_bound: 0.71,
        weeks: 4,
        window_end: "2026-11-23",
      },
    ],
    events: [
      {
        created_at: "2026-11-24T06:00:00Z",
        action: "model.rolled_back",
        target_id: MODEL_CHAMPION,
        model_version_id: MODEL_CHAMPION,
        reason: "coverage_breach",
        details: { reason: "coverage_breach" },
      },
    ],
    ...overrides,
  };
}
