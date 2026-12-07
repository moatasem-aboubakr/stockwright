/** Short names for the generated product API types (src/api/schema.d.ts, from the server's OpenAPI). */
import type { components } from "../../api/schema";

type Schemas = components["schemas"];

export type UploadKind = Schemas["UploadKind"];
export type UploadStatus = Schemas["UploadStatus"];
export type UploadView = Schemas["UploadView"];
export type UploadPage = Schemas["Page_UploadView_"];
export type QuarantineReason = Schemas["QuarantineReason"];
export type QuarantineRow = Schemas["QuarantineRowView"];
export type QuarantinePage = Schemas["Page_QuarantineRowView_"];

export type CatalogItem = Schemas["CatalogItem"];
export type CatalogPage = Schemas["Page_CatalogItem_"];
export type CatalogSku = Schemas["CatalogSku"];
export type HistoryPoint = Schemas["HistoryPoint"];
export type InventoryPoint = Schemas["InventoryPoint"];
export type ProductPatch = Schemas["ProductPatch"];
export type ProductView = Schemas["ProductView"];
export type SupplySettings = Schemas["SupplySettingsView"];
export type SupplySettingsBody = Schemas["SupplySettingsBody"];

export type BacktestStatus = Schemas["BacktestStatus"];
export type BacktestView = Schemas["BacktestView"];
export type BacktestPage = Schemas["Page_BacktestView_"];
export type BacktestSummary = Schemas["BacktestSummary"];
export type BacktestSkuDetail = Schemas["BacktestSkuDetail"];
export type BacktestForecastPoint = Schemas["BacktestForecastPoint"];
export type Headline = Schemas["Headline"];
export type Interval = Schemas["Interval"];
export type FamilyRow = Schemas["FamilyRow"];
export type ClassRow = Schemas["ClassRow"];
export type DecisionSummary = Schemas["DecisionSummary"];
export type FrontierPoint = Schemas["FrontierPoint"];
export type MatchedPoint = Schemas["MatchedPoint"];
export type SkuMetric = Schemas["SkuMetric"];
export type SkuDecision = Schemas["SkuDecision"];

export type LatestForecast = Schemas["LatestForecast"];
export type ForecastRun = Schemas["ForecastRunView"];
export type ForecastSummaryItem = Schemas["ForecastSummaryItem"];
export type FanChartData = Schemas["FanChart"];
export type WeekPoint = Schemas["WeekPoint"];

export type ProposalStatus = Schemas["ProposalStatus"];
export type ProposalView = Schemas["ProposalView"];
export type ProposalPage = Schemas["Page_ProposalView_"];
export type ProposalDetail = Schemas["ProposalDetail"];
export type ProposalLine = Schemas["ProposalLineView"];

export type ModelStage = Schemas["ModelStage"];
export type ModelView = Schemas["ModelView"];
export type ModelPage = Schemas["Page_ModelView_"];
export type GateDecision = Schemas["GateDecisionView"];
export type GateDecisionPage = Schemas["Page_GateDecisionView_"];
export type GateOutcome = Schemas["GateOutcome"];
export type PromotionResult = Schemas["PromotionResult"];
export type GatePreviewResult = Schemas["GatePreviewView"];
export type RollbackResult = Schemas["RollbackResult"];

export type MonitoringView = Schemas["MonitoringView"];
export type MonitorPoint = Schemas["MonitorPointView"];
export type MonitorSeries = Schemas["SeriesView"];
export type MonitoringEvent = Schemas["EventView"];
