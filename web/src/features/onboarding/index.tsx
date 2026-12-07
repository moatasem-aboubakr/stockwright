/**
 * Get started: the onboarding checklist (upload orders, products and inventory; confirm supply settings
 * including the merchant's current N-weeks rule; run the first backtest), with progress read from the
 * API, plus the CSV templates and their column reference.
 */
import { useQuery } from "@tanstack/react-query";
import type { ReactNode } from "react";

import { api, unwrap } from "../../api/client";
import { productPath } from "../../app/routes";
import { useOrg } from "../../auth/OrgContext";
import { Alert } from "../../components/Alert";
import { Badge } from "../../components/Badge";
import { Button, ButtonLink } from "../../components/Button";
import { Icon } from "../../components/Icon";
import { Panel } from "../../components/Page";
import { ErrorState, LoadingState } from "../../components/Status";
import { DataTable, type Column } from "../../components/Table";
import { Tabs } from "../../components/Tabs";
import { formatInteger } from "../../lib/format";
import { ProductHeader, ProgressBar, RoleHint, saveBlob } from "../product/common";
import { productKeys } from "../product/keys";
import type { UploadKind } from "../product/types";
import { checklist, completed, type StepId, type StepState } from "./progress";
import { TEMPLATES, templateBlob, type TemplateColumn } from "./templates";

const SECTION = "Get started";

const STATE_BADGE: Record<
  StepState,
  { label: string; tone: "success" | "info" | "danger" | "neutral" }
> = {
  done: { label: "Done", tone: "success" },
  in_progress: { label: "In progress", tone: "info" },
  failed: { label: "Needs attention", tone: "danger" },
  todo: { label: "To do", tone: "neutral" },
};

export default function OnboardingFeature() {
  const { org } = useOrg();
  const uploads = useQuery({
    queryKey: productKeys.uploadOverview(org.id),
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/orgs/{org_id}/uploads", {
          params: { path: { org_id: org.id }, query: { limit: 200 } },
        }),
      ),
  });
  const supply = useQuery({
    queryKey: productKeys.supply(org.id),
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/orgs/{org_id}/settings/supply", { params: { path: { org_id: org.id } } }),
      ),
  });
  const backtests = useQuery({
    queryKey: productKeys.backtestList(org.id, 0),
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/orgs/{org_id}/backtests", {
          params: { path: { org_id: org.id }, query: { limit: 20 } },
        }),
      ),
  });

  const error = uploads.error ?? supply.error ?? backtests.error;
  const loading = uploads.isPending || supply.isPending || backtests.isPending;

  return (
    <div className="sw-stack sw-stack--lg">
      <ProductHeader
        title={SECTION}
        section={SECTION}
        description="Five steps from your sales history to evidence you can check before trusting any order suggestion."
      />
      {error ? (
        <ErrorState
          error={error}
          onRetry={() => {
            void uploads.refetch();
            void supply.refetch();
            void backtests.refetch();
          }}
        />
      ) : loading ? (
        <LoadingState label="Loading your progress…" />
      ) : (
        <Checklist
          steps={checklist(uploads.data?.items ?? [], supply.data, backtests.data?.items ?? [])}
          ruleCoverWeeks={supply.data?.rule_cover_weeks}
          ruleLookbackWeeks={supply.data?.rule_lookback_weeks}
          orderRows={uploads.data?.items
            .filter((u) => u.kind === "orders" && u.status === "accepted")
            .reduce((sum, u) => sum + u.rows_accepted, 0)}
        />
      )}
      <TemplatesPanel />
    </div>
  );
}

function Checklist({
  steps,
  ruleCoverWeeks,
  ruleLookbackWeeks,
  orderRows,
}: {
  steps: ReturnType<typeof checklist>;
  ruleCoverWeeks: number | undefined;
  ruleLookbackWeeks: number | undefined;
  orderRows: number | undefined;
}) {
  const { org, can } = useOrg();
  const done = completed(steps);
  const data = (kind: UploadKind) => `${productPath(org.id, "data")}?kind=${kind}`;
  const content: Record<StepId, { title: string; text: ReactNode; action: ReactNode }> = {
    orders: {
      title: "Upload your order history",
      text:
        orderRows !== undefined && orderRows > 0
          ? `${formatInteger(orderRows)} order lines accepted so far.`
          : "Sales by order line, from your shop or point-of-sale export. Admins can also send them with an API key.",
      action: can("operate") ? (
        <ButtonLink to={data("orders")} size="sm">
          Upload orders
        </ButtonLink>
      ) : (
        <RoleHint capability="operate" what="upload data" />
      ),
    },
    products: {
      title: "Upload your products",
      text: "Unit costs, minimum order quantities, case packs and lead times. Missing costs are simulated and labelled as such.",
      action: can("operate") ? (
        <ButtonLink to={data("products")} size="sm">
          Upload products
        </ButtonLink>
      ) : (
        <RoleHint capability="operate" what="upload data" />
      ),
    },
    inventory: {
      title: "Upload a stock count",
      text: "Units on hand and on order today. Order proposals need it for every SKU.",
      action: can("operate") ? (
        <ButtonLink to={data("inventory")} size="sm">
          Upload inventory
        </ButtonLink>
      ) : (
        <RoleHint capability="operate" what="upload data" />
      ),
    },
    supply: {
      title: "Confirm your supply settings and current rule",
      text:
        ruleCoverWeeks !== undefined && ruleLookbackWeeks !== undefined
          ? `Stockwright compares itself with how you order today. Currently set to: order up to ${ruleCoverWeeks} weeks of average sales over the last ${ruleLookbackWeeks} weeks. Also set your service target, lead times and budget.`
          : "Tell Stockwright how you order today (your N-weeks rule), your service target, lead times and budget.",
      action: (
        <ButtonLink to={productPath(org.id, "data", "supply")} size="sm">
          {can("approve") ? "Review settings" : "View settings"}
        </ButtonLink>
      ),
    },
    backtest: {
      title: "Run your first backtest",
      text: "Replays your own history to show how forecasts and orders would have performed against your rule, with confidence intervals.",
      action: can("operate") ? (
        <ButtonLink to={productPath(org.id, "evidence")} size="sm" variant="primary">
          Go to evidence
        </ButtonLink>
      ) : (
        <RoleHint capability="operate" what="run backtests" />
      ),
    },
  };

  return (
    <Panel title="Your progress">
      <div className="sw-stack">
        <ProgressBar
          label="Steps completed"
          value={done}
          max={steps.length}
          valueText={`${done} of ${steps.length}`}
        />
        <ol className="sw-checklist" aria-label="Onboarding steps">
          {steps.map((step, index) => {
            const item = content[step.id];
            const badge = STATE_BADGE[step.state];
            return (
              <li
                key={step.id}
                className={
                  step.state === "done"
                    ? "sw-checklist__item sw-checklist__item--done"
                    : "sw-checklist__item"
                }
              >
                <span className="sw-checklist__marker" aria-hidden="true">
                  {step.state === "done" ? <Icon name="check" size={14} /> : index + 1}
                </span>
                <div>
                  <h3 className="sw-checklist__title">
                    {item.title} <span className="sw-visually-hidden">({badge.label})</span>
                  </h3>
                  <p className="sw-checklist__text">{item.text}</p>
                </div>
                <div className="sw-checklist__action">
                  <Badge tone={badge.tone}>{badge.label}</Badge>
                  {item.action}
                </div>
              </li>
            );
          })}
        </ol>
        {done === steps.length && (
          <Alert tone="success" title="You're set up">
            Next, review the evidence and promote a model to champion on the Models page; forecasts
            and order proposals follow from the champion.
          </Alert>
        )}
      </div>
    </Panel>
  );
}

const COLUMN_TABLE: Column<TemplateColumn>[] = [
  {
    id: "name",
    header: "Column",
    rowHeader: true,
    cell: (c) => <code className="sw-code">{c.name}</code>,
  },
  {
    id: "required",
    header: "Required",
    cell: (c) => (c.required ? "Required" : <span className="sw-muted">Optional</span>),
  },
  { id: "format", header: "Format", cell: (c) => c.format },
  { id: "description", header: "Meaning", cell: (c) => c.description },
];

function TemplatesPanel() {
  const kinds: UploadKind[] = ["orders", "products", "inventory"];
  return (
    <Panel
      title="CSV templates"
      description="UTF-8 CSV with a header row, optionally gzip-compressed (.csv.gz). Headers are matched ignoring case; any column not listed here rejects the file."
    >
      <Tabs
        label="Templates"
        items={kinds.map((kind) => {
          const template = TEMPLATES[kind];
          return {
            id: kind,
            label: template.title,
            panel: (
              <div className="sw-stack">
                <div className="sw-inline">
                  <p className="sw-prose">{template.summary}</p>
                  <Button
                    size="sm"
                    icon={<Icon name="download" />}
                    onClick={() => saveBlob(templateBlob(kind), template.filename)}
                  >
                    Download {template.title.toLowerCase()} template
                  </Button>
                </div>
                <DataTable
                  caption={`${template.title} columns`}
                  columns={COLUMN_TABLE}
                  rows={template.columns}
                  rowKey={(c) => c.name}
                  density="compact"
                />
              </div>
            ),
          };
        })}
      />
    </Panel>
  );
}
