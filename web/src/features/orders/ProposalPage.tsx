/**
 * One order proposal: totals and budget use, the comparison with the merchant's rule, every line with
 * its rounding notes and an explanation, approve/reject for admins (with the four-eyes rule), and the
 * CSV export of approved proposals.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo, useState } from "react";
import { Link, useParams } from "react-router";

import { api, unwrap } from "../../api/client";
import { userMessage } from "../../api/errors";
import { productPath } from "../../app/routes";
import { useMe } from "../../auth/AuthContext";
import { useOrg } from "../../auth/OrgContext";
import { Alert } from "../../components/Alert";
import { Badge } from "../../components/Badge";
import { Button } from "../../components/Button";
import { Checkbox, TextField } from "../../components/Field";
import { ConfirmDialog } from "../../components/ConfirmDialog";
import { DateTime } from "../../components/DateTime";
import { Dialog } from "../../components/Dialog";
import { Icon } from "../../components/Icon";
import { Meter } from "../../components/Meter";
import { DescriptionList, Panel } from "../../components/Page";
import { Pagination } from "../../components/Pagination";
import { Stat, StatGrid } from "../../components/Stat";
import { ErrorState, LoadingState } from "../../components/Status";
import { DataTable, type Column } from "../../components/Table";
import { useToast } from "../../components/ToastContext";
import { formatInteger, formatNumber, formatPercent } from "../../lib/format";
import { formatWeek } from "../../charts";
import { ChampionBreachNotice } from "../product/BreachNotice";
import { ProductHeader, RoleHint, downloadFrom, useMemberNames } from "../product/common";
import { formatPoints, formatUnits, numberAt, stringAt } from "../product/format";
import { productKeys } from "../product/keys";
import { PROPOSAL_STATUS, skipReasonLabel } from "../product/labels";
import type { ProposalDetail, ProposalLine } from "../product/types";
import {
  lineNotes,
  protectionQuantiles,
  readTotals,
  rounding,
  ruleComparison,
  type Totals,
} from "./lines";
import { SECTION, money } from "./ProposalsPage";

const LINES_PAGE = 50;

export type DecisionBlock = "role" | "own_proposal" | "not_draft" | null;

/**
 * Why the signed-in member can't approve or reject this proposal (null when they can). Mirrors the API's
 * four-eyes rule (services/orders.py): deciding your own proposal is refused only while another admin or
 * owner could decide it, so the only admin of an organisation with analysts or viewers is never stuck.
 * `otherDeciders` is null while the member list loads; the rule then assumes someone else could decide.
 */
export function decisionBlock(
  proposal: Pick<ProposalDetail, "status" | "created_by">,
  options: { canApprove: boolean; userId: string; otherDeciders: number | null },
): DecisionBlock {
  if (proposal.status !== "draft") return "not_draft";
  if (!options.canApprove) return "role";
  if (proposal.created_by === options.userId && (options.otherDeciders ?? 1) > 0)
    return "own_proposal";
  return null;
}

export function ProposalPage() {
  const { proposalId = "" } = useParams();
  const { org } = useOrg();
  const proposal = useQuery({
    queryKey: productKeys.proposal(org.id, proposalId),
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/orgs/{org_id}/order-proposals/{proposal_id}", {
          params: { path: { org_id: org.id, proposal_id: proposalId } },
        }),
      ),
  });
  const back = (
    <Link to={productPath(org.id, "orders")} className="sw-inline sw-inline--tight">
      <Icon name="chevronLeft" /> All proposals
    </Link>
  );
  if (proposal.isPending) return <LoadingState label="Loading the proposal…" />;
  if (proposal.isError) {
    return (
      <div className="sw-stack">
        {back}
        <ErrorState
          error={proposal.error}
          title="This proposal couldn't be loaded"
          onRetry={() => void proposal.refetch()}
        />
      </div>
    );
  }
  const p = proposal.data;
  const totals = readTotals(p.totals);
  return (
    <div className="sw-stack sw-stack--lg">
      {back}
      <ProductHeader
        title={
          totals.orderWeek
            ? `Order for the week of ${formatWeek(totals.orderWeek)}`
            : "Order proposal"
        }
        section={SECTION}
        eyebrow={
          <span className="sw-inline sw-inline--tight">
            Proposal{" "}
            <Badge tone={PROPOSAL_STATUS[p.status].tone}>{PROPOSAL_STATUS[p.status].label}</Badge>
          </span>
        }
        description={
          <>
            Drafted <DateTime value={p.created_at} /> from the forecast of the week of{" "}
            {totals.forecastOrigin ? formatWeek(totals.forecastOrigin) : "—"}.
          </>
        }
      />
      {p.status === "draft" && <ChampionBreachNotice />}
      <DecisionPanel proposal={p} totals={totals} />
      <SummaryPanel totals={totals} />
      <LinesPanel lines={p.lines} totals={totals} />
    </div>
  );
}

function DecisionPanel({ proposal, totals }: { proposal: ProposalDetail; totals: Totals }) {
  const { org, can } = useOrg();
  const me = useMe();
  const toast = useToast();
  const queryClient = useQueryClient();
  const { nameOf, otherDeciders } = useMemberNames();
  const [confirm, setConfirm] = useState<"approve" | "reject" | null>(null);
  const block = decisionBlock(proposal, {
    canApprove: can("approve"),
    userId: me.user.id,
    otherDeciders,
  });

  const exportCsv = useMutation({
    mutationFn: () =>
      downloadFrom(
        api.GET("/api/v1/orgs/{org_id}/order-proposals/{proposal_id}/export.csv", {
          params: { path: { org_id: org.id, proposal_id: proposal.id } },
          parseAs: "blob",
        }),
        `stockwright-order-${totals.orderWeek ?? proposal.id}.csv`,
      ),
    onSuccess: (name) =>
      toast.show({ tone: "success", title: "Export downloaded", description: name }),
  });

  async function decide(approve: boolean) {
    const path = approve
      ? "/api/v1/orgs/{org_id}/order-proposals/{proposal_id}/approve"
      : "/api/v1/orgs/{org_id}/order-proposals/{proposal_id}/reject";
    await unwrap(
      api.POST(path, { params: { path: { org_id: org.id, proposal_id: proposal.id } } }),
    );
    await queryClient.invalidateQueries({ queryKey: productKeys.proposals(org.id) });
    toast.show({ tone: "success", title: approve ? "Proposal approved" : "Proposal rejected" });
  }

  const exportable = proposal.status === "approved" || proposal.status === "exported";
  return (
    <Panel title="Decision">
      <div className="sw-stack">
        <DescriptionList
          items={[
            { term: "Drafted by", detail: nameOf(proposal.created_by) },
            ...(proposal.decided_at
              ? [
                  {
                    term: proposal.status === "rejected" ? "Rejected by" : "Approved by",
                    detail: (
                      <>
                        {nameOf(proposal.decided_by)}, <DateTime value={proposal.decided_at} />
                      </>
                    ),
                  },
                ]
              : []),
          ]}
        />
        {block === "own_proposal" && (
          <Alert tone="info" title="Another admin needs to decide">
            You drafted this proposal. To keep two people on every order, another admin or owner
            approves or rejects it.
          </Alert>
        )}
        {block === "role" && <RoleHint capability="approve" what="approve or reject proposals" />}
        {proposal.status === "draft" && block === null && (
          <div className="sw-inline">
            <Button variant="primary" onClick={() => setConfirm("approve")}>
              Approve
            </Button>
            <Button variant="danger" onClick={() => setConfirm("reject")}>
              Reject
            </Button>
          </div>
        )}
        {exportable && (
          <div className="sw-stack">
            <div>
              <Button
                icon={<Icon name="download" />}
                onClick={() => exportCsv.mutate()}
                loading={exportCsv.isPending}
              >
                Download purchase order CSV
              </Button>
            </div>
            <p className="sw-muted sw-text-sm">
              One row per SKU with a quantity to order. Each download is recorded in the audit log.
            </p>
            {exportCsv.isError && (
              <Alert tone="danger" live>
                {userMessage(exportCsv.error)}
              </Alert>
            )}
          </div>
        )}
      </div>
      <ConfirmDialog
        open={confirm === "approve"}
        onClose={() => setConfirm(null)}
        title="Approve this proposal?"
        tone="primary"
        confirmLabel="Approve"
        onConfirm={() => decide(true)}
      >
        <p>
          {formatInteger(totals.units)} units across {formatInteger(totals.linesOrdered)} SKUs,
          costing {money(totals.orderCost, totals.currency)}
          {totals.simulatedCosts ? " (some costs simulated)" : ""}. Approving lets anyone in the
          organisation export it.
        </p>
      </ConfirmDialog>
      <ConfirmDialog
        open={confirm === "reject"}
        onClose={() => setConfirm(null)}
        title="Reject this proposal?"
        confirmLabel="Reject"
        onConfirm={() => decide(false)}
      >
        <p>
          It stays in the list as rejected and can't be exported. Draft a new one after fixing the
          inputs.
        </p>
      </ConfirmDialog>
    </Panel>
  );
}

const SERVICE_VS_FILL =
  "The service target is the chance of not running out over the lead time plus one review period; " +
  "the fill rate is the share of units demanded that are sold. They measure different things and " +
  "differ, especially when the budget, a minimum order or case packs change the order.";

function SummaryPanel({ totals: t }: { totals: Totals }) {
  const diffFill =
    t.expectedFillRate !== null && t.rule.fillRate !== null
      ? t.expectedFillRate - t.rule.fillRate
      : null;
  return (
    <Panel
      title="Summary"
      description={`Service target ${formatPercent(t.serviceLevel, { digits: 1 })}, reviewed every ${t.reviewPeriodWeeks ?? "—"} ${t.reviewPeriodWeeks === 1 ? "week" : "weeks"}.`}
    >
      <div className="sw-stack">
        <StatGrid>
          <Stat
            label="SKUs to order"
            value={formatInteger(t.linesOrdered)}
            detail={`of ${formatInteger(t.lines)} reviewed`}
          />
          <Stat label="Units" value={formatInteger(t.units)} />
          <Stat
            label="Cost"
            value={money(t.orderCost, t.currency)}
            detail={t.simulatedCosts ? "Includes simulated unit costs" : undefined}
          />
          <Stat
            label="Expected fill rate"
            value={formatPercent(t.expectedFillRate)}
            detail="Share of the demand in the review cycle this order covers that it is expected to meet"
          />
        </StatGrid>
        <p className="sw-muted sw-text-sm">{SERVICE_VS_FILL}</p>
        {t.budgetCap !== null ? (
          <div className="sw-stack">
            <Meter
              label={`Budget used${t.currency ? ` (${t.currency})` : ""}`}
              value={Math.round(t.orderCost ?? 0)}
              max={Math.round(t.budgetCap)}
            />
            {t.budgetBinding && (
              <Alert tone="warning" title="The budget limited this order">
                Without the cap it would cost {money(t.unconstrainedCost, t.currency)}. Units were
                removed where they help fill rate least.
              </Alert>
            )}
          </div>
        ) : (
          <p className="sw-muted">No budget cap is set.</p>
        )}
        <section aria-labelledby="rule-comparison">
          <h3 id="rule-comparison" className="sw-panel__title">
            Compared with your {t.rule.coverWeeks ?? "N"}-week rule
          </h3>
          <DescriptionList
            items={[
              {
                term: "Units",
                detail: `${formatInteger(t.units)} proposed, ${formatInteger(t.rule.units)} by your rule`,
              },
              {
                term: "Cost",
                detail: `${money(t.orderCost, t.currency)} proposed, ${money(t.rule.cost, t.currency)} by your rule`,
              },
              {
                term: "Expected fill rate",
                detail: `${formatPercent(t.expectedFillRate)} proposed, ${formatPercent(t.rule.fillRate)} by your rule (${formatPoints(diffFill)})`,
              },
            ]}
          />
          <p className="sw-muted sw-text-sm">
            Expected values come from the forecast distribution; they are estimates, not guarantees.
          </p>
        </section>
        {t.skippedCount > 0 && (
          <Alert tone="warning" title={`${formatInteger(t.skippedCount)} SKUs were left out`}>
            <ul className="sw-list">
              {Object.entries(t.skippedByReason).map(([reason, n]) => (
                <li key={reason}>
                  {skipReasonLabel(reason)}: {formatInteger(n)}
                </li>
              ))}
            </ul>
          </Alert>
        )}
      </div>
    </Panel>
  );
}

function LinesPanel({ lines, totals }: { lines: ProposalLine[]; totals: Totals }) {
  const [showAll, setShowAll] = useState(false);
  const [query, setQuery] = useState("");
  const [page, setPage] = useState(0);
  const [explaining, setExplaining] = useState<ProposalLine | null>(null);
  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    return lines.filter(
      (l) => (showAll || l.quantity > 0) && (!q || l.sku.toLowerCase().includes(q)),
    );
  }, [lines, showAll, query]);
  const pageCount = Math.max(1, Math.ceil(filtered.length / LINES_PAGE));
  const current = Math.min(page, pageCount - 1);
  const shown = filtered.slice(current * LINES_PAGE, (current + 1) * LINES_PAGE);

  const columns: Column<ProposalLine>[] = [
    { id: "sku", header: "SKU", rowHeader: true, cell: (l) => l.sku },
    {
      id: "qty",
      header: "Order",
      numeric: true,
      cell: (l) => <strong>{formatUnits(l.quantity)}</strong>,
    },
    { id: "s", header: "Order-up-to", numeric: true, cell: (l) => formatUnits(l.order_up_to) },
    {
      id: "ip",
      header: "Stock + on order",
      numeric: true,
      cell: (l) => formatUnits(l.inventory_position),
    },
    {
      id: "fill",
      header: "Expected fill",
      numeric: true,
      cell: (l) => formatPercent(l.expected_fill_rate),
    },
    {
      id: "cost",
      header: "Cost",
      numeric: true,
      cell: (l) => money(l.expected_cost, totals.currency),
    },
    {
      id: "rule",
      header: "Your rule",
      numeric: true,

      cell: (l) => formatUnits(ruleComparison(l).quantity),
    },
    {
      id: "notes",
      header: "Notes",
      cell: (l) => {
        const notes = lineNotes(l);
        return notes.length === 0 ? null : (
          <span className="sw-flags">
            {notes.map((n) => (
              <Badge key={n.id} tone={n.id === "budget" ? "warning" : "neutral"}>
                {n.label}
              </Badge>
            ))}
          </span>
        );
      },
    },
    {
      id: "explain",
      header: "Explanation",
      hideHeader: true,
      align: "end",
      cell: (l) => (
        <Button size="sm" variant="ghost" onClick={() => setExplaining(l)}>
          Why? <span className="sw-visually-hidden">Explain the order for {l.sku}</span>
        </Button>
      ),
    },
  ];

  return (
    <Panel
      title="Lines"
      description="Order = order-up-to level minus stock and units on order, then rounded for minimum order and case pack."
    >
      <div className="sw-stack">
        <div className="sw-toolbar">
          <TextField
            label="Find a SKU"
            type="search"
            value={query}
            onChange={(event) => {
              setQuery(event.target.value);
              setPage(0);
            }}
          />
          <Checkbox
            label="Include SKUs with nothing to order"
            checked={showAll}
            onChange={(event) => {
              setShowAll(event.target.checked);
              setPage(0);
            }}
          />
        </div>
        <DataTable
          caption="Proposed order lines"
          captionHidden
          columns={columns}
          rows={shown}
          rowKey={(l) => l.sku}
          density="compact"
          empty={showAll ? "No lines match." : "Nothing to order for these SKUs."}
        />
        <Pagination
          label="Order lines pagination"
          hasPrevious={current > 0}
          hasNext={current < pageCount - 1}
          onPrevious={() => setPage(current - 1)}
          onNext={() => setPage(current + 1)}
          range={{
            from: filtered.length === 0 ? 0 : current * LINES_PAGE + 1,
            to: Math.min((current + 1) * LINES_PAGE, filtered.length),
            total: filtered.length,
          }}
        />
      </div>
      {explaining && (
        <ExplainDialog line={explaining} totals={totals} onClose={() => setExplaining(null)} />
      )}
    </Panel>
  );
}

export function ExplainDialog({
  line,
  totals,
  onClose,
}: {
  line: ProposalLine;
  totals: Totals;
  onClose: () => void;
}) {
  const d = line.details;
  const r = rounding(line);
  const rule = ruleComparison(line);
  const quantiles = protectionQuantiles(line);
  const service = numberAt(d, "service_level") ?? totals.serviceLevel;
  const review = numberAt(d, "review_period_weeks") ?? totals.reviewPeriodWeeks;
  const leadMean = numberAt(d, "lead_time", "mean_weeks");
  const leadCv = numberAt(d, "lead_time", "cv");
  const asOf = stringAt(d, "inventory_as_of");
  const notes = lineNotes(line);
  // The protection interval is the lead time plus the review period: its expected demand is the lead-time
  // demand plus the review cycle's (expected_cycle_demand alone covers only the review period).
  const leadDemand = numberAt(d, "expected_lead_time_demand");
  const cycleDemand = numberAt(d, "expected_cycle_demand");
  const protectionDemand =
    leadDemand !== null && cycleDemand !== null ? leadDemand + cycleDemand : null;
  return (
    <Dialog
      open
      onClose={onClose}
      size="lg"
      title={`Why order ${formatUnits(line.quantity)} of ${line.sku}?`}
      description="How this line was worked out, step by step."
      footer={<Button onClick={onClose}>Done</Button>}
    >
      <ol className="sw-explain">
        <li>
          <div>
            <h3>What you have</h3>
            <p>
              {formatUnits(numberAt(d, "on_hand"))} on hand plus{" "}
              {formatUnits(numberAt(d, "on_order"))} on order
              {asOf ? ` (counted ${formatWeek(asOf)})` : ""}: an inventory position of{" "}
              {formatUnits(line.inventory_position)}.
            </p>
          </div>
        </li>
        <li>
          <div>
            <h3>What you might sell before the next order arrives</h3>
            <p>
              Lead time {leadMean === null ? "—" : `${formatNumber(leadMean, { digits: 1 })} weeks`}
              {leadCv !== null ? ` (variability ${formatNumber(leadCv, { digits: 2 })})` : ""} plus
              the {review ?? "—"}-week review period. Expected demand over that time:{" "}
              {formatUnits(protectionDemand)} units.
            </p>
            {quantiles.length > 0 && (
              <DescriptionList
                items={quantiles.map(([p, q]) => ({
                  term: `${formatPercent(p, { digits: 0 })} chance of selling at most`,
                  detail: `${formatUnits(q)} units`,
                }))}
              />
            )}
          </div>
        </li>
        <li>
          <div>
            <h3>The order-up-to level</h3>
            <p>
              To meet a {formatPercent(service, { digits: 1 })} service target, stock should cover
              that demand {formatPercent(service, { digits: 1 })} of the time: an order-up-to level
              of {formatUnits(line.order_up_to)} units.
            </p>
          </div>
        </li>
        <li>
          <div>
            <h3>The quantity</h3>
            <p>
              Order-up-to {formatUnits(line.order_up_to)} minus position{" "}
              {formatUnits(line.inventory_position)} leaves{" "}
              {formatUnits(Math.max(0, r.shortfall ?? line.order_up_to - line.inventory_position))}{" "}
              units short. Minimum order {formatInteger(r.moq)}, case pack{" "}
              {formatInteger(r.casePack)}: {formatUnits(r.afterRounding)} after rounding
              {r.budgetTrimmed ? `, then ${formatUnits(line.quantity)} after the budget cap` : ""}.
            </p>
            {notes.length > 0 && (
              <ul className="sw-list">
                {notes.map((n) => (
                  <li key={n.id}>{n.text}</li>
                ))}
              </ul>
            )}
          </div>
        </li>
        <li>
          <div>
            <h3>What to expect</h3>
            <DescriptionList
              items={[
                { term: "Expected fill rate", detail: formatPercent(line.expected_fill_rate) },
                { term: "Order cost", detail: money(line.expected_cost, totals.currency) },
                {
                  term: "Expected holding cost",
                  detail: money(numberAt(d, "expected_holding_cost"), totals.currency),
                },
                {
                  term: "Expected lost-sales cost",
                  detail: money(numberAt(d, "expected_lost_sales_cost"), totals.currency),
                },
              ]}
            />
          </div>
        </li>
        <li>
          <div>
            <h3>What your rule would have done</h3>
            <p>
              Your {rule.coverWeeks ?? "N"}-week rule (average of the last{" "}
              {rule.lookbackWeeks ?? "L"} weeks) sets the level at {formatUnits(rule.orderUpTo)}{" "}
              units and orders {formatUnits(rule.quantity)}, with an expected fill rate of{" "}
              {formatPercent(rule.fillRate)} for {money(rule.cost, totals.currency)}.
            </p>
          </div>
        </li>
      </ol>
    </Dialog>
  );
}
