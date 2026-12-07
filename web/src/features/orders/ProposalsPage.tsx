/** Order proposals: draft one from the latest forecast, and the list of proposals. */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useState } from "react";
import { Link, useNavigate } from "react-router";

import { api, unwrap } from "../../api/client";
import { isApiError } from "../../api/errors";
import { productPath } from "../../app/routes";
import { isActiveOrg, useOrg } from "../../auth/OrgContext";
import { Alert } from "../../components/Alert";
import { Badge } from "../../components/Badge";
import { Button, ButtonLink } from "../../components/Button";
import { DateTime } from "../../components/DateTime";
import { SelectField } from "../../components/Field";
import { FormError } from "../../components/FormError";
import { Panel } from "../../components/Page";
import { Pagination } from "../../components/Pagination";
import { DataTable, type Column } from "../../components/Table";
import { useToast } from "../../components/ToastContext";
import { formatCurrency, formatInteger, formatPercent } from "../../lib/format";
import { formatWeek } from "../../charts";
import { ChampionBreachNotice } from "../product/BreachNotice";
import { ProductHeader, RoleHint, useMemberNames, usePaging } from "../product/common";
import { productKeys } from "../product/keys";
import { PROPOSAL_STATUS } from "../product/labels";
import type { ProposalStatus, ProposalView } from "../product/types";
import { readTotals } from "./lines";

export const SECTION = "Orders";
const PAGE_SIZE = 20;
const STATUSES: ProposalStatus[] = ["draft", "approved", "rejected", "exported"];

function isStatus(value: string): value is ProposalStatus {
  return (STATUSES as string[]).includes(value);
}

export function money(value: number | null, currency: string | null): string {
  if (value === null) return "—";
  return currency ? formatCurrency(value, currency) : formatInteger(value);
}

export function ProposalsPage() {
  const { can } = useOrg();
  return (
    <div className="sw-stack sw-stack--lg">
      <ProductHeader
        title={SECTION}
        section={SECTION}
        description="Order proposals: how much of each SKU to order this week, why, and what your rule would have ordered. An analyst drafts, an admin approves."
      />
      <ChampionBreachNotice />
      {can("operate") ? (
        <CreatePanel />
      ) : (
        <Panel title="Draft a proposal">
          <RoleHint capability="operate" what="draft order proposals" />
        </Panel>
      )}
      <ProposalList />
    </div>
  );
}

function CreatePanel() {
  const { org } = useOrg();
  const toast = useToast();
  const navigate = useNavigate();
  const queryClient = useQueryClient();
  const create = useMutation({
    mutationFn: () =>
      unwrap(
        api.POST("/api/v1/orgs/{org_id}/order-proposals", {
          params: { path: { org_id: org.id } },
          body: {},
        }),
      ),
    onSuccess: async (proposal) => {
      queryClient.setQueryData(productKeys.proposal(org.id, proposal.id), proposal);
      await queryClient.invalidateQueries({ queryKey: productKeys.proposals(org.id) });
      if (isActiveOrg(org.id)) {
        toast.show({ tone: "success", title: "Draft proposal created" });
        void navigate(productPath(org.id, "orders", proposal.id));
        return;
      }
      // Drafting takes a moment; a user who switched organisation meanwhile stays where they are.
      toast.show({
        tone: "success",
        title: `Draft proposal created in ${org.name}`,
        description: "Open it from that organisation's Orders page.",
      });
    },
  });
  return (
    <Panel
      title="Draft a proposal"
      description="Uses the latest forecast, your newest stock counts and the supply settings. Nothing is ordered until an admin approves and you export it."
    >
      <div className="sw-stack">
        {isApiError(create.error, "no_forecast") ? (
          <Alert
            tone="info"
            title="No forecast yet"
            live
            actions={
              <ButtonLink size="sm" to={productPath(org.id, "forecasts")}>
                Go to forecasts
              </ButtonLink>
            }
          >
            Run a forecast before drafting a proposal.
          </Alert>
        ) : (
          <FormError error={create.error} />
        )}
        <div>
          <Button variant="primary" onClick={() => create.mutate()} loading={create.isPending}>
            Draft proposal
          </Button>
        </div>
      </div>
    </Panel>
  );
}

function ProposalList() {
  const { org } = useOrg();
  const { nameOf } = useMemberNames();
  const [status, setStatus] = useState<ProposalStatus | null>(null);
  const paging = usePaging(PAGE_SIZE);
  const list = useQuery({
    queryKey: productKeys.proposalList(org.id, status, paging.offset),
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/orgs/{org_id}/order-proposals", {
          params: {
            path: { org_id: org.id },
            query: { offset: paging.offset, limit: PAGE_SIZE, ...(status ? { status } : {}) },
          },
        }),
      ),
    placeholderData: (previous) => previous,
  });
  const columns: Column<ProposalView>[] = [
    {
      id: "created",
      header: "Created",
      rowHeader: true,
      cell: (p) => (
        <Link to={productPath(org.id, "orders", p.id)}>
          <DateTime value={p.created_at} />
        </Link>
      ),
    },
    {
      id: "status",
      header: "Status",
      cell: (p) => (
        <Badge tone={PROPOSAL_STATUS[p.status].tone}>{PROPOSAL_STATUS[p.status].label}</Badge>
      ),
    },
    {
      id: "week",
      header: "Order week",
      cell: (p) => {
        const week = readTotals(p.totals).orderWeek;
        return week ? formatWeek(week) : "—";
      },
    },
    {
      id: "lines",
      header: "SKUs to order",
      numeric: true,
      cell: (p) => formatInteger(readTotals(p.totals).linesOrdered),
    },
    {
      id: "cost",
      header: "Cost",
      numeric: true,
      cell: (p) => {
        const t = readTotals(p.totals);
        return money(t.orderCost, t.currency);
      },
    },
    {
      id: "fill",
      header: "Expected fill",
      numeric: true,
      cell: (p) => formatPercent(readTotals(p.totals).expectedFillRate),
    },
    { id: "by", header: "Drafted by", cell: (p) => nameOf(p.created_by) },
  ];
  return (
    <Panel title="Proposals">
      <div className="sw-stack">
        <div className="sw-toolbar">
          <SelectField
            label="Status"
            options={[
              { value: "", label: "All" },
              ...STATUSES.map((s) => ({ value: s, label: PROPOSAL_STATUS[s].label })),
            ]}
            value={status ?? ""}
            onChange={(event) => {
              setStatus(isStatus(event.target.value) ? event.target.value : null);
              paging.reset();
            }}
          />
        </div>
        <DataTable
          caption="Order proposals, newest first"
          captionHidden
          columns={columns}
          rows={list.data?.items}
          rowKey={(p) => p.id}
          loading={list.isPending}
          error={list.error}
          onRetry={() => void list.refetch()}
          empty={status ? "No proposals with this status." : "No proposals yet."}
        />
        <Pagination
          label="Proposals pagination"
          {...paging.pagination(list.data?.total, list.isPlaceholderData)}
        />
      </div>
    </Panel>
  );
}
