/**
 * Model registry: the champion, every version with its stage and backtest metrics, gated promotion
 * (admins; the dialog explains the test before it runs and shows its result), rollback, and the history
 * of gate decisions.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useId, useState } from "react";
import { Link } from "react-router";

import { api, unwrap } from "../../api/client";
import { isApiError, userMessage } from "../../api/errors";
import { productPath } from "../../app/routes";
import { useOrg } from "../../auth/OrgContext";
import { Alert } from "../../components/Alert";
import { Badge, type BadgeTone } from "../../components/Badge";
import { Button } from "../../components/Button";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { DateTime } from "../../components/DateTime";
import { Dialog } from "../../components/Dialog";
import { FormError } from "../../components/FormError";
import { DescriptionList, Panel } from "../../components/Page";
import { Stat, StatGrid } from "../../components/Stat";
import { EmptyState, ErrorState, LoadingState } from "../../components/Status";
import { DataTable, type Column } from "../../components/Table";
import { useToast } from "../../components/ToastContext";
import { formatNumber, formatPercent, formatSkill } from "../../lib/format";
import { originCount } from "../product/format";
import { ProductHeader, RoleHint, useMemberNames } from "../product/common";
import { productKeys } from "../product/keys";
import { GATE_OUTCOME, MODEL_STAGE, familyLabel, shortId } from "../product/labels";
import type { GateDecision, GatePreviewResult, ModelView, PromotionResult } from "../product/types";
import { gatePreview, modelMetrics } from "./gate";
import { ModelsNav, SECTION, invalidateModelQueries } from "./shared";

const LIST_LIMIT = 200;

export function useModels() {
  const { org } = useOrg();
  return useQuery({
    queryKey: productKeys.modelList(org.id),
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/orgs/{org_id}/models", {
          params: { path: { org_id: org.id }, query: { limit: LIST_LIMIT } },
        }),
      ),
  });
}

export function useGateDecisions() {
  const { org } = useOrg();
  return useQuery({
    queryKey: productKeys.gateDecisions(org.id),
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/orgs/{org_id}/gate-decisions", {
          params: { path: { org_id: org.id }, query: { limit: LIST_LIMIT } },
        }),
      ),
  });
}

export function modelName(model: ModelView | null | undefined): string {
  return model ? `${familyLabel(model.family)} · ${shortId(model.id)}` : "—";
}

function formatP(value: number | null): string {
  if (value === null) return "—";
  return value < 0.001 ? "< 0.001" : formatNumber(value, { digits: 3 });
}

export function RegistryPage() {
  const models = useModels();
  const decisions = useGateDecisions();
  const items = models.data?.items ?? [];
  const champion = items.find((m) => m.stage === "champion") ?? null;
  return (
    <div className="sw-stack sw-stack--lg">
      <ProductHeader
        title={SECTION}
        section={SECTION}
        description="Each backtest saves its best model as a candidate. A candidate becomes champion only by passing a statistical gate against the current champion; a champion whose live coverage drifts is rolled back."
      />
      <ModelsNav />
      <ChampionPanel champion={champion} models={items} />
      <VersionsPanel
        models={items}
        decisions={decisions.data?.items ?? []}
        loading={models.isPending}
        error={models.error}
        onRetry={() => void models.refetch()}
      />
      <DecisionsPanel
        models={items}
        decisions={decisions.data?.items}
        loading={decisions.isPending}
        error={decisions.error}
        onRetry={() => void decisions.refetch()}
      />
    </div>
  );
}

function ChampionPanel({
  champion,
  models,
}: {
  champion: ModelView | null;
  models: readonly ModelView[];
}) {
  const { org, can } = useOrg();
  const toast = useToast();
  const queryClient = useQueryClient();
  const [confirming, setConfirming] = useState(false);
  if (!champion) {
    return (
      <Panel title="Champion">
        <EmptyState title="No champion yet">
          Run a backtest on the <Link to={productPath(org.id, "evidence")}>Evidence</Link> page,
          then promote its candidate below. Forecasts and order proposals need a champion.
        </EmptyState>
      </Panel>
    );
  }
  const m = modelMetrics(champion);
  const previous = champion.parent_id ? models.find((x) => x.id === champion.parent_id) : undefined;
  return (
    <Panel
      title="Champion"
      description={MODEL_STAGE.champion.description}
      actions={
        can("approve") ? (
          <Button
            variant="danger"
            size="sm"
            onClick={() => setConfirming(true)}
            disabled={!champion.parent_id}
          >
            Roll back
          </Button>
        ) : undefined
      }
    >
      <div className="sw-stack">
        <StatGrid>
          <Stat
            label="Model"
            value={familyLabel(champion.family)}
            detail={`Version ${shortId(champion.id)}`}
          />
          <Stat
            label="Champion since"
            value={<DateTime value={champion.promoted_at} mode="date" />}
          />
          <Stat label="Backtest error (SQL)" value={formatNumber(m.sql, { digits: 3 })} />
          <Stat
            label="80% / 95% covered"
            value={`${formatPercent(m.coverage80)} / ${formatPercent(m.coverage95)}`}
            detail="In its backtest"
          />
        </StatGrid>
        {!can("approve") && <RoleHint capability="approve" what="promote or roll back models" />}
        {can("approve") && !champion.parent_id && (
          <p className="sw-muted sw-text-sm">
            This is the first champion, so there is nothing to roll back to.
          </p>
        )}
      </div>
      <ConfirmDialog
        open={confirming}
        onClose={() => setConfirming(false)}
        title="Roll back the champion?"
        confirmLabel="Roll back"
        onConfirm={async () => {
          const result = await unwrap(
            api.POST("/api/v1/orgs/{org_id}/models/{model_id}/rollback", {
              params: { path: { org_id: org.id, model_id: champion.id } },
            }),
          );
          await invalidateModelQueries(queryClient, org.id);
          toast.show({
            tone: "success",
            title: "Champion rolled back",
            description: `${modelName(result.restored)} is champion again.`,
          });
        }}
      >
        <p>
          {previous ? modelName(previous) : "The previous champion"} becomes champion again and the
          next forecast uses it. {modelName(champion)} is marked rejected: it can't be promoted or
          restored afterwards. This is recorded in the audit log.
        </p>
      </ConfirmDialog>
    </Panel>
  );
}

function VersionsPanel({
  models,
  decisions,
  loading,
  error,
  onRetry,
}: {
  models: readonly ModelView[];
  decisions: readonly GateDecision[];
  loading: boolean;
  error: unknown;
  onRetry: () => void;
}) {
  const { org, can } = useOrg();
  const [promoting, setPromoting] = useState<ModelView | null>(null);
  const columns: Column<ModelView>[] = [
    {
      id: "model",
      header: "Model",
      rowHeader: true,
      sortValue: (m) => m.created_at,
      cell: (m) => (
        <span className="sw-cell-stack">
          <span>{familyLabel(m.family)}</span>
          <span className="sw-muted sw-text-sm">
            Version{" "}
            <code className="sw-code" title={m.id}>
              {shortId(m.id)}
            </code>
          </span>
        </span>
      ),
    },
    {
      id: "stage",
      header: "Stage",
      sortValue: (m) => m.stage,
      cell: (m) => (
        <Badge tone={MODEL_STAGE[m.stage].tone}>
          <abbr className="sw-class-badge__abbr" title={MODEL_STAGE[m.stage].description}>
            {MODEL_STAGE[m.stage].label}
          </abbr>
        </Badge>
      ),
    },
    {
      id: "sql",
      header: "Error (SQL)",
      numeric: true,
      sortValue: (m) => modelMetrics(m).sql,
      cell: (m) => {
        const x = modelMetrics(m);
        return (
          <span className="sw-cell-stack">
            <span>{formatNumber(x.sql, { digits: 3 })}</span>
            {x.sqlLow !== null && x.sqlHigh !== null && (
              <span className="sw-muted sw-text-sm">
                CI {formatNumber(x.sqlLow, { digits: 3 })} to{" "}
                {formatNumber(x.sqlHigh, { digits: 3 })}
              </span>
            )}
          </span>
        );
      },
    },
    {
      id: "skill",
      header: "Error vs benchmark",
      numeric: true,
      sortValue: (m) => modelMetrics(m).relativeSkill,
      cell: (m) => formatSkill(modelMetrics(m).relativeSkill),
    },
    {
      id: "coverage",
      header: "80% / 95% covered",
      numeric: true,
      cell: (m) => {
        const x = modelMetrics(m);
        return `${formatPercent(x.coverage80)} / ${formatPercent(x.coverage95)}`;
      },
    },
    {
      id: "evidence",
      header: "Evidence",
      cell: (m) => {
        const id = modelMetrics(m).backtestId;
        return id ? (
          <Link to={productPath(org.id, "evidence", id)}>Backtest report</Link>
        ) : (
          <span className="sw-muted">—</span>
        );
      },
    },
    {
      id: "created",
      header: "Created",
      sortValue: (m) => m.created_at,
      cell: (m) => <DateTime value={m.created_at} mode="date" />,
    },
    {
      id: "actions",
      header: "Actions",
      hideHeader: true,
      align: "end",
      cell: (m) =>
        can("approve") && (m.stage === "candidate" || m.stage === "shadow") ? (
          <Button size="sm" onClick={() => setPromoting(m)}>
            Promote… <span className="sw-visually-hidden">{modelName(m)}</span>
          </Button>
        ) : null,
    },
  ];
  return (
    <Panel
      title="All versions"
      description="Error and coverage are from each version's own backtest."
    >
      <DataTable
        caption="Model versions"
        captionHidden
        columns={columns}
        rows={loading ? undefined : models}
        rowKey={(m) => m.id}
        loading={loading}
        error={error}
        onRetry={onRetry}
        defaultSort={{ columnId: "created", direction: "descending" }}
        empty="No model versions yet. Each backtest adds one."
      />
      {promoting && (
        <PromoteDialog
          candidate={promoting}
          models={models}
          decisions={decisions}
          onClose={() => setPromoting(null)}
        />
      )}
    </Panel>
  );
}

/** The fields a recorded gate decision and a preview share. */
type GateFigures = Pick<
  GateDecision,
  "outcome" | "p_value" | "alpha_k" | "look" | "statistic" | "ci_low" | "ci_high"
>;

const PREVIEW_OUTCOME: Record<GatePreviewResult["outcome"], { label: string; tone: BadgeTone }> = {
  promote: { label: "Would promote", tone: "success" },
  keep: { label: "Would keep the champion", tone: "warning" },
  insufficient_data: { label: "Not enough data to test", tone: "neutral" },
};

/**
 * Promotion in two steps: the dialog first asks the server what the gate would decide now (GET
 * gate-preview: the same test on the same held-out origins, nothing recorded), and only then offers to
 * record the decision. The recorded decision re-runs the test under the organisation lock.
 */
export function PromoteDialog({
  candidate,
  models,
  decisions,
  onClose,
}: {
  candidate: ModelView;
  models: readonly ModelView[];
  decisions: readonly GateDecision[];
  onClose: () => void;
}) {
  const { org } = useOrg();
  const queryClient = useQueryClient();
  const local = gatePreview(candidate, models, decisions);
  const metrics = modelMetrics(candidate);
  const [result, setResult] = useState<PromotionResult | null>(null);
  const previewTitleId = `gate-preview${useId()}`;
  const preview = useQuery({
    queryKey: productKeys.gatePreview(org.id, candidate.id),
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/orgs/{org_id}/models/{model_id}/gate-preview", {
          params: { path: { org_id: org.id, model_id: candidate.id } },
        }),
      ),
    enabled: local.promotable,
    staleTime: 0,
    gcTime: 0,
  });
  const promote = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST("/api/v1/orgs/{org_id}/models/{model_id}/promote", {
          params: { path: { org_id: org.id, model_id: candidate.id } },
        }),
      ),
    onSuccess: async (outcome) => {
      setResult(outcome);
      await invalidateModelQueries(queryClient, org.id);
    },
  });

  if (result) {
    return (
      <Dialog
        open
        onClose={onClose}
        title={
          result.decision.outcome === "promote"
            ? `${familyLabel(candidate.family)} is now champion`
            : "The champion stays"
        }
        footer={
          <Button variant="primary" onClick={onClose} data-autofocus="">
            Done
          </Button>
        }
      >
        <div className="sw-stack" role="status">
          <GateResult decision={result.decision} />
        </div>
      </Dialog>
    );
  }

  // The latest answer wins: when a refetch (window focus, retry) fails, an earlier preview is stale and
  // is not shown next to a refusal or an error.
  const previewData = preview.isError ? undefined : preview.data;
  const reference = previewData?.reference ?? local.reference;
  const against =
    reference === "champion" && local.champion
      ? `the current champion, ${modelName(local.champion)}`
      : `the ${familyLabel(metrics.benchmark ?? "seasonal_naive").toLowerCase()} benchmark (there is no champion yet)`;
  // A refusal of the preview (stale evidence, already decided) applies to promotion just the same.
  const refused = isApiError(preview.error) && preview.error.kind === "conflict";
  const previewFailed = preview.isError && !refused;
  const outcome = previewData?.outcome;
  const canConfirm =
    local.promotable && !refused && outcome !== "insufficient_data" && !preview.isPending;
  const confirmLabel = previewFailed
    ? "Run gate and promote if it passes"
    : outcome === "keep"
      ? "Record the decision"
      : "Promote to champion";

  return (
    <Dialog
      open
      onClose={onClose}
      dismissible={!promote.isPending}
      size="lg"
      title={`Promote ${modelName(candidate)}?`}
      footer={
        <>
          <Button onClick={onClose} disabled={promote.isPending}>
            Cancel
          </Button>
          <Button
            variant={outcome === "keep" ? "danger" : "primary"}
            onClick={() => promote.mutate()}
            loading={promote.isPending || (local.promotable && preview.isPending)}
            disabled={!canConfirm && !(local.promotable && preview.isPending)}
          >
            {confirmLabel}
          </Button>
        </>
      }
    >
      <div className="sw-stack">
        <DescriptionList
          items={[
            { term: "Compared with", detail: against },
            {
              term: "Evidence",
              detail: (
                <>
                  Per-week forecast errors from the held-out origins of its backtest
                  {metrics.backtestId && (
                    <>
                      {" "}
                      (<Link to={productPath(org.id, "evidence", metrics.backtestId)}>report</Link>)
                    </>
                  )}
                  : error {formatNumber(metrics.sql, { digits: 3 })},{" "}
                  {metrics.relativeSkill === null
                    ? "no comparison with the benchmark is available."
                    : `${formatSkill(metrics.relativeSkill)} than the benchmark.`}
                </>
              ),
            },
            {
              term: "Test",
              detail: `A one-sided studentised block bootstrap on the mean per-week loss difference, look ${
                previewData?.look ?? local.look
              } against this ${reference === "champion" ? "champion" : "benchmark"}.`,
            },
          ]}
        />
        {local.stale && (
          <Alert tone="warning" title="This evidence is out of date">
            This candidate was backtested against a different champion. Run a new backtest so it is
            compared with the current one.
          </Alert>
        )}
        {local.alreadyDecided && (
          <Alert tone="info" title="Already decided">
            The gate already tested this candidate against the current champion on{" "}
            <DateTime value={local.alreadyDecided.created_at} mode="date" />:{" "}
            {GATE_OUTCOME[local.alreadyDecided.outcome].label.toLowerCase()}.
          </Alert>
        )}
        {local.promotable && (
          <section className="sw-stack" aria-labelledby={previewTitleId}>
            <h3 id={previewTitleId}>What the gate would decide now</h3>
            {previewData ? (
              <div className="sw-stack" role="status">
                <GateResult decision={previewData} mode="preview" />
                <p className="sw-muted sw-text-sm">
                  Tested on {originCount(previewData.n_origins, "held-out ")} from the candidate's
                  backtest. This preview records nothing and uses none of the gate's attempts;
                  promoting runs the same test on the same data and records the decision with your
                  name.
                </p>
              </div>
            ) : refused ? (
              <Alert tone="warning" title="This candidate can't be promoted">
                {userMessage(preview.error)}
              </Alert>
            ) : previewFailed ? (
              <ErrorState
                error={preview.error}
                title="The preview couldn't be loaded"
                onRetry={() => void preview.refetch()}
              />
            ) : (
              <LoadingState label="Running the gate without recording it…" lines={2} />
            )}
          </section>
        )}
        <p className="sw-muted sw-text-sm">
          The threshold halves with every recorded decision against the same champion, so repeated
          attempts can't wear the gate down.
        </p>
        {local.promotable && outcome === "promote" && (
          <Alert tone="info">
            {familyLabel(candidate.family)} becomes champion straight away and drives the next
            forecast;
            {local.champion
              ? " the current champion is archived and can be restored with Roll back."
              : ""}{" "}
            The decision is recorded with your name.
          </Alert>
        )}
        {local.promotable && outcome === "keep" && (
          <Alert tone="warning" title="The gate would keep the current champion">
            Recording this decision rejects the candidate for good and makes the next attempt
            against this champion stricter. Close this dialog to leave the candidate as it is.
          </Alert>
        )}
        {local.promotable && previewFailed && (
          <Alert tone="info">
            You can still run the gate: it promotes {familyLabel(candidate.family)} only if the test
            passes, and the decision is recorded either way.
          </Alert>
        )}
        <FormError error={promote.error} />
      </div>
    </Dialog>
  );
}

export function GateResult({
  decision,
  mode = "decided",
}: {
  decision: GateFigures;
  /** A preview speaks in the conditional; a recorded decision in the past tense. */
  mode?: "decided" | "preview";
}) {
  const outcome =
    mode === "preview" ? PREVIEW_OUTCOME[decision.outcome] : GATE_OUTCOME[decision.outcome];
  const below = decision.p_value !== null && decision.p_value < decision.alpha_k;
  return (
    <>
      <p>
        <Badge tone={outcome.tone}>{outcome.label}</Badge>
      </p>
      <DescriptionList
        items={[
          {
            term: "p-value",
            detail:
              decision.p_value === null
                ? "Not computed"
                : `${formatP(decision.p_value)}, ${below ? "below" : "not below"} the threshold ${formatNumber(decision.alpha_k, { digits: 4 })} (look ${decision.look})`,
          },
          {
            term: "Mean loss reduction",
            detail: `${formatNumber(decision.statistic, { digits: 4 })} per week (positive means the challenger forecast better)`,
          },
          {
            term: "Confidence interval",
            detail:
              decision.ci_low === null || decision.ci_high === null
                ? "—"
                : `${formatNumber(decision.ci_low, { digits: 4 })} to ${formatNumber(decision.ci_high, { digits: 4 })}`,
          },
        ]}
      />
      {decision.outcome === "insufficient_data" && (
        <p>
          There {mode === "preview" ? "are" : "were"} too few scored weeks to test. Run a backtest
          once more history has arrived.
        </p>
      )}
      {decision.outcome === "keep" &&
        (mode === "preview" ? (
          <p>
            The challenger's advantage could be chance at this threshold, so the gate would keep the
            champion.
          </p>
        ) : (
          <p>
            The challenger's advantage could be chance at this threshold, so the champion stays. The
            candidate is now rejected.
          </p>
        ))}
    </>
  );
}

function DecisionsPanel({
  models,
  decisions,
  loading,
  error,
  onRetry,
}: {
  models: readonly ModelView[];
  decisions: GateDecision[] | undefined;
  loading: boolean;
  error: unknown;
  onRetry: () => void;
}) {
  const { nameOf } = useMemberNames();
  const byId = new Map(models.map((m) => [m.id, m]));
  const columns: Column<GateDecision>[] = [
    {
      id: "date",
      header: "Decided",
      rowHeader: true,
      sortValue: (d) => d.created_at,
      cell: (d) => <DateTime value={d.created_at} />,
    },
    { id: "challenger", header: "Challenger", cell: (d) => modelName(byId.get(d.challenger_id)) },
    {
      id: "against",
      header: "Against",
      cell: (d) => (d.champion_id ? modelName(byId.get(d.champion_id)) : "Benchmark"),
    },
    { id: "look", header: "Look", numeric: true, cell: (d) => d.look },
    {
      id: "stat",
      header: "Loss reduction",
      numeric: true,
      cell: (d) => formatNumber(d.statistic, { digits: 4 }),
    },
    {
      id: "p",
      header: "p-value vs threshold",
      numeric: true,
      cell: (d) => `${formatP(d.p_value)} vs ${formatNumber(d.alpha_k, { digits: 4 })}`,
    },
    {
      id: "ci",
      header: "Confidence interval",
      numeric: true,
      cell: (d) =>
        d.ci_low === null || d.ci_high === null
          ? "—"
          : `${formatNumber(d.ci_low, { digits: 4 })} to ${formatNumber(d.ci_high, { digits: 4 })}`,
    },
    {
      id: "outcome",
      header: "Outcome",
      cell: (d) => (
        <Badge tone={GATE_OUTCOME[d.outcome].tone}>{GATE_OUTCOME[d.outcome].label}</Badge>
      ),
    },
    {
      id: "by",
      header: "Approved by",
      cell: (d) => (d.approved_by ? nameOf(d.approved_by) : <span className="sw-muted">—</span>),
    },
  ];
  return (
    <Panel
      title="Gate decisions"
      description="Every promotion attempt, with the test that decided it. A challenger is promoted only when its p-value is below that look's threshold."
    >
      <DataTable
        caption="Gate decisions, newest first"
        captionHidden
        columns={columns}
        rows={decisions}
        rowKey={(d) => d.id}
        loading={loading}
        error={error}
        onRetry={onRetry}
        density="compact"
        empty="No promotion attempts yet."
      />
    </Panel>
  );
}
