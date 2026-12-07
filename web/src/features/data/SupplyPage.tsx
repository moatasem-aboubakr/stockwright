/**
 * Supply settings: the merchant's current N-weeks rule (the baseline every backtest and proposal is
 * compared with), the service target, review period, lead-time and cost defaults and the budget cap.
 * Admins edit them; everyone else sees them read-only.
 */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState, type SubmitEvent } from "react";

import { api, unwrap } from "../../api/client";
import { useOrg } from "../../auth/OrgContext";
import { Alert } from "../../components/Alert";
import { Button } from "../../components/Button";
import { DateTime } from "../../components/DateTime";
import { Fieldset, TextField } from "../../components/Field";
import { ErrorSummary } from "../../components/ErrorSummary";
import { FormError } from "../../components/FormError";
import { DescriptionList, Panel } from "../../components/Page";
import { ErrorState, LoadingState } from "../../components/Status";
import { useToast } from "../../components/ToastContext";
import { formatCurrency, formatNumber, formatPercent } from "../../lib/format";
import { useFormErrors } from "../../lib/forms";
import { ProductHeader, RoleHint } from "../product/common";
import { productKeys } from "../product/keys";
import { fieldText, parseNumberField, percentText, type NumberRule } from "../product/numbers";
import type { SupplySettings, SupplySettingsBody } from "../product/types";
import { DataNav, SECTION, useSupplySettings } from "./shared";

type SupplyField =
  | "rule_cover_weeks"
  | "rule_lookback_weeks"
  | "service_level"
  | "review_period_weeks"
  | "default_lead_time_mean_weeks"
  | "default_lead_time_cv"
  | "holding_cost_rate"
  | "budget_cap"
  | "currency";

/** Field rules in the units people type (percentages for the service level and holding cost). */
const RULES: Record<Exclude<SupplyField, "currency">, NumberRule> = {
  rule_cover_weeks: { min: 1, max: 52, integer: true },
  rule_lookback_weeks: { min: 1, max: 52, integer: true },
  service_level: { min: 50, max: 99.5 },
  review_period_weeks: { min: 1, max: 52, integer: true },
  default_lead_time_mean_weeks: { min: 0, minExclusive: true, max: 52 },
  default_lead_time_cv: { min: 0, max: 3 },
  holding_cost_rate: { min: 0, max: 200 },
  budget_cap: { min: 0, minExclusive: true, max: 1e12, optional: true },
};

export function ruleSentence(coverWeeks: number, lookbackWeeks: number): string {
  return `Each review, order enough to bring stock up to ${coverWeeks} ${
    coverWeeks === 1 ? "week" : "weeks"
  } of sales, where a week of sales is the average of the last ${lookbackWeeks} ${
    lookbackWeeks === 1 ? "week" : "weeks"
  }.`;
}

/** Validates the form's text and builds the PUT body (percentages converted back to ratios). */
export function supplyBody(
  text: Record<SupplyField, string>,
):
  | { ok: true; body: SupplySettingsBody }
  | { ok: false; errors: Partial<Record<SupplyField, string>> } {
  const errors: Partial<Record<SupplyField, string>> = {};
  const values: Partial<Record<keyof typeof RULES, number | null>> = {};
  for (const key of Object.keys(RULES) as (keyof typeof RULES)[]) {
    const parsed = parseNumberField(text[key], RULES[key]);
    if (parsed.ok) values[key] = parsed.value;
    else errors[key] = parsed.message;
  }
  const currency = text.currency.trim().toUpperCase();
  if (!/^[A-Z]{3}$/.test(currency))
    errors.currency = "Enter a three-letter currency code, such as EUR or GBP.";
  if (Object.keys(errors).length > 0) return { ok: false, errors };
  const v = values as Record<keyof typeof RULES, number | null>;
  return {
    ok: true,
    body: {
      rule_cover_weeks: v.rule_cover_weeks ?? 0,
      rule_lookback_weeks: v.rule_lookback_weeks ?? 0,
      service_level: Number(((v.service_level ?? 0) / 100).toFixed(6)),
      review_period_weeks: v.review_period_weeks ?? 0,
      default_lead_time_mean_weeks: v.default_lead_time_mean_weeks ?? 0,
      default_lead_time_cv: v.default_lead_time_cv ?? 0,
      holding_cost_rate: Number(((v.holding_cost_rate ?? 0) / 100).toFixed(6)),
      budget_cap: v.budget_cap,
      currency,
    },
  };
}

function initialText(s: SupplySettings): Record<SupplyField, string> {
  return {
    rule_cover_weeks: fieldText(s.rule_cover_weeks),
    rule_lookback_weeks: fieldText(s.rule_lookback_weeks),
    service_level: percentText(s.service_level),
    review_period_weeks: fieldText(s.review_period_weeks),
    default_lead_time_mean_weeks: fieldText(s.default_lead_time_mean_weeks),
    default_lead_time_cv: fieldText(s.default_lead_time_cv),
    holding_cost_rate: percentText(s.holding_cost_rate),
    budget_cap: fieldText(s.budget_cap),
    currency: s.currency,
  };
}

export function SupplyPage() {
  const { can } = useOrg();
  const supply = useSupplySettings();
  return (
    <div className="sw-stack sw-stack--lg">
      <ProductHeader
        title="Supply settings"
        section={SECTION}
        description="How you order today and what you want from orders. Backtests and order proposals use these."
      />
      <DataNav />
      {supply.isPending ? (
        <LoadingState label="Loading supply settings…" />
      ) : supply.isError ? (
        <ErrorState error={supply.error} onRetry={() => void supply.refetch()} />
      ) : (
        <>
          {supply.data.updated_at ? (
            <p className="sw-muted">
              Last saved <DateTime value={supply.data.updated_at} />.
            </p>
          ) : (
            <Alert tone="info" title="These are the defaults">
              Nobody has saved supply settings yet. Check the ordering rule below matches how you
              order today: the evidence report compares Stockwright with it.
            </Alert>
          )}
          {can("approve") ? (
            <SupplyForm settings={supply.data} />
          ) : (
            <SupplyReadOnly settings={supply.data} />
          )}
        </>
      )}
    </div>
  );
}

function SupplyReadOnly({ settings: s }: { settings: SupplySettings }) {
  return (
    <Panel title="Current settings">
      <div className="sw-stack">
        <DescriptionList
          items={[
            {
              term: "Current ordering rule",
              detail: ruleSentence(s.rule_cover_weeks, s.rule_lookback_weeks),
            },
            { term: "Service target", detail: formatPercent(s.service_level) },
            {
              term: "Review period",
              detail: `Every ${s.review_period_weeks} ${s.review_period_weeks === 1 ? "week" : "weeks"}`,
            },
            {
              term: "Default lead time",
              detail: `${formatNumber(s.default_lead_time_mean_weeks, { digits: 1 })} weeks (variability ${formatNumber(s.default_lead_time_cv, { digits: 2 })})`,
            },
            {
              term: "Holding cost",
              detail: `${formatPercent(s.holding_cost_rate, { digits: 0 })} of unit cost per year`,
            },
            {
              term: "Budget per order",
              detail: s.budget_cap === null ? "No cap" : formatCurrency(s.budget_cap, s.currency),
            },
            { term: "Currency", detail: s.currency },
          ]}
        />
        <RoleHint capability="approve" what="change supply settings" />
      </div>
    </Panel>
  );
}

function SupplyForm({ settings }: { settings: SupplySettings }) {
  const { org } = useOrg();
  const toast = useToast();
  const queryClient = useQueryClient();
  const { formRef, fieldErrors, formError, summary, showErrors, showApiError } =
    useFormErrors<SupplyField>();
  const [text, setText] = useState(() => initialText(settings));

  const save = useMutation({
    mutationFn: (body: SupplySettingsBody) =>
      unwrap(
        api.PUT("/api/v1/orgs/{org_id}/settings/supply", {
          params: { path: { org_id: org.id } },
          body,
        }),
      ),
    onSuccess: (saved) => {
      queryClient.setQueryData(productKeys.supply(org.id), saved);
      setText(initialText(saved));
      toast.show({ tone: "success", title: "Supply settings saved" });
    },
    onError: (error) => showApiError(error),
  });

  function submit(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    const result = supplyBody(text);
    if (!result.ok) {
      showErrors(result.errors);
      return;
    }
    save.mutate(result.body);
  }

  const field = (name: SupplyField) => ({
    value: text[name],
    onChange: (event: { target: { value: string } }) =>
      setText((current) => ({ ...current, [name]: event.target.value })),
    error: fieldErrors[name],
  });
  const cover = parseNumberField(text.rule_cover_weeks, RULES.rule_cover_weeks);
  const lookback = parseNumberField(text.rule_lookback_weeks, RULES.rule_lookback_weeks);

  return (
    <form
      ref={formRef}
      className="sw-stack sw-stack--lg"
      onSubmit={submit}
      noValidate
      aria-label="Supply settings"
    >
      <ErrorSummary items={summary} />
      <Panel
        title="How you order today"
        description="Your current rule of thumb. Every backtest replays it next to Stockwright's policy on your own history."
      >
        <div className="sw-stack">
          <Fieldset legend="Your N-weeks rule">
            <div className="sw-form-row">
              <TextField
                label="Cover (N weeks)"
                inputMode="numeric"
                description="Order up to this many weeks of sales."
                {...field("rule_cover_weeks")}
              />
              <TextField
                label="Average over (weeks)"
                inputMode="numeric"
                description="Weeks of recent sales the average uses."
                {...field("rule_lookback_weeks")}
              />
            </div>
          </Fieldset>
          {cover.ok && lookback.ok && cover.value !== null && lookback.value !== null && (
            <p className="sw-muted" aria-live="polite">
              {ruleSentence(cover.value, lookback.value)}
            </p>
          )}
        </div>
      </Panel>
      <Panel title="What you want from orders">
        <div className="sw-form-row">
          <TextField
            label="Service target (%)"
            inputMode="decimal"
            description="Chance of not running out over the lead time plus one review period, 50 to 99.5. This is not the fill rate (the share of units demanded that are sold), so the two differ."
            {...field("service_level")}
          />
          <TextField
            label="Review period (weeks)"
            inputMode="numeric"
            description="How often you place orders."
            {...field("review_period_weeks")}
          />
          <TextField
            label="Budget per order"
            optional
            inputMode="decimal"
            description="Proposals are trimmed to fit; blank means no cap."
            {...field("budget_cap")}
          />
          <TextField
            label="Currency"
            maxLength={3}
            autoCapitalize="characters"
            description="Three-letter code, e.g. EUR."
            {...field("currency")}
          />
        </div>
      </Panel>
      <Panel
        title="Defaults"
        description="Used for SKUs whose product settings don't say otherwise."
      >
        <div className="sw-form-row">
          <TextField
            label="Lead time (weeks)"
            inputMode="decimal"
            {...field("default_lead_time_mean_weeks")}
          />
          <TextField
            label="Lead-time variability (CV)"
            inputMode="decimal"
            description="0 means always on time."
            {...field("default_lead_time_cv")}
          />
          <TextField
            label="Holding cost (% of unit cost per year)"
            inputMode="decimal"
            description="Storage, capital and shrinkage; 25 is common."
            {...field("holding_cost_rate")}
          />
        </div>
      </Panel>
      <FormError error={formError} />
      <div>
        <Button type="submit" variant="primary" loading={save.isPending}>
          Save supply settings
        </Button>
      </div>
    </form>
  );
}
