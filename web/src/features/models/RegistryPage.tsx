/**
 * Model registry: the champion, every version with its stage and backtest metrics, gated promotion
 * (admins; the dialog explains the test before it runs and shows its result), rollback, and the history
 * of gate decisions.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link } from "react-router";

import { api, unwrap } from "../../api/client";
import { productPath } from "../../app/routes";
import { useOrg } from "../../auth/OrgContext";
import { Alert } from "../../components/Alert";
import { Badge } from "../../components/Badge";
import { Button } from "../../components/Button";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { DateTime } from "../../components/DateTime";
import { Dialog } from "../../components/Dialog";
import { FormError } from "../../components/FormError";
import { DescriptionList, Panel } from "../../components/Page";
import { Stat, StatGrid } from "../../components/Stat";
import { EmptyState } from "../../components/Status";
import { DataTable, type Column } from "../../components/Table";
import { useToast } from "../../components/ToastContext";
import { formatNumber, formatPercent } from "../../lib/format";
import { ProductHeader, RoleHint, useMemberNames } from "../product/common";
import { productKeys } from "../product/keys";
import { GATE_OUTCOME, MODEL_STAGE, familyLabel, shortId } from "../product/labels";
import type { GateDecision, ModelView, PromotionResult } from "../product/types";
import { gatePreview, modelMetrics } from "./gate";
import { ModelsNav, SECTION } from "./shared";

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
          await queryClient.invalidateQueries({ queryKey: productKeys.models(org.id) });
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
      header: "Better than benchmark",
      numeric: true,
      sortValue: (m) => modelMetrics(m).relativeSkill,
      cell: (m) => formatPercent(modelMetrics(m).relativeSkill),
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
  const preview = gatePreview(candidate, models, decisions);
  const metrics = modelMetrics(candidate);
  const [result, setResult] = useState<PromotionResult | null>(null);
  const promote = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST("/api/v1/orgs/{org_id}/models/{model_id}/promote", {
          params: { path: { org_id: org.id, model_id: candidate.id } },
        }),
      ),
    onSuccess: async (outcome) => {
      setResult(outcome);
      await queryClient.invalidateQueries({ queryKey: productKeys.models(org.id) });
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

  const against =
    preview.reference === "champion" && preview.champion
      ? `the current champion, ${modelName(preview.champion)}`
      : `the ${familyLabel(metrics.benchmark ?? "seasonal_naive").toLowerCase()} benchmark (there is no champion yet)`;

  return (
    <Dialog
      open
      onClose={onClose}
      dismissible={!promote.isPending}
      size="lg"
      title={`Run the promotion gate for ${modelName(candidate)}?`}
      footer={
        <>
          <Button onClick={onClose} disabled={promote.isPending}>
            Cancel
          </Button>
          <Button
            variant="primary"
            onClick={() => promote.mutate()}
            loading={promote.isPending}
            disabled={!preview.promotable}
          >
            Run gate and promote if it passes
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
                  Per-week forecast errors from the same backtest
                  {metrics.backtestId && (
                    <>
                      {" "}
                      (<Link to={productPath(org.id, "evidence", metrics.backtestId)}>report</Link>)
                    </>
                  )}
                  : error {formatNumber(metrics.sql, { digits: 3 })},{" "}
                  {formatPercent(metrics.relativeSkill)} better than the benchmark.
                </>
              ),
            },
            {
              term: "Test",
              detail: `A one-sided studentised block bootstrap on the mean per-week loss difference. Look ${preview.look} against this ${
                preview.reference === "champion" ? "champion" : "benchmark"
              }${preview.alphaK !== null ? `: it promotes only if p < ${formatNumber(preview.alphaK, { digits: 4 })}` : ""}.`,
            },
          ]}
        />
        <p className="sw-muted sw-text-sm">
          The threshold halves with every look against the same champion, so repeated attempts can't
          wear the gate down.
          {preview.alpha === null ? " The exact threshold is shown with the result." : ""}
        </p>
        {preview.stale && (
          <Alert tone="warning" title="This evidence is out of date">
            This candidate was backtested against a different champion. Run a new backtest so it is
            compared with the current one.
          </Alert>
        )}
        {preview.alreadyDecided && (
          <Alert tone="info" title="Already decided">
            The gate already tested this candidate against the current champion on{" "}
            <DateTime value={preview.alreadyDecided.created_at} mode="date" />:{" "}
            {GATE_OUTCOME[preview.alreadyDecided.outcome].label.toLowerCase()}.
          </Alert>
        )}
        {preview.promotable && (
          <Alert tone="info">
            If the test passes, {familyLabel(candidate.family)} becomes champion straight away and
            drives the next forecast;
            {preview.champion
              ? " the current champion is archived and can be restored with Roll back."
              : ""}{" "}
            If it fails, this candidate is marked rejected. Either way the decision is recorded with
            your name.
          </Alert>
        )}
        <FormError error={promote.error} />
      </div>
    </Dialog>
  );
}

export function GateResult({ decision }: { decision: GateDecision }) {
  const outcome = GATE_OUTCOME[decision.outcome];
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
          There were too few scored weeks to test. Run a backtest once more history has arrived.
        </p>
      )}
      {decision.outcome === "keep" && (
        <p>
          The challenger's advantage could be chance at this threshold, so the champion stays. The
          candidate is now rejected.
        </p>
      )}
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
