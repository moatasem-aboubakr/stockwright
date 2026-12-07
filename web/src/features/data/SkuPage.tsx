/**
 * One SKU: demand statistics and class, data-quality flags, the weekly history chart, stock snapshots,
 * and the product settings that drive order proposals (analysts and above can edit them).
 */
import { useMutation, useQueryClient } from "@tanstack/react-query";
import { useState, type SubmitEvent } from "react";
import { Link } from "react-router";

import { api, unwrap } from "../../api/client";
import { productPath } from "../../app/routes";
import { useOrg } from "../../auth/OrgContext";
import { Button } from "../../components/Button";
import { Checkbox, TextField } from "../../components/Field";
import { ErrorSummary } from "../../components/ErrorSummary";
import { FormError } from "../../components/FormError";
import { Icon } from "../../components/Icon";
import { DescriptionList, Panel } from "../../components/Page";
import { Stat, StatGrid } from "../../components/Stat";
import { ErrorState, LoadingState } from "../../components/Status";
import { DataTable } from "../../components/Table";
import { useToast } from "../../components/ToastContext";
import { formatCurrency, formatInteger, formatNumber } from "../../lib/format";
import { useFormErrors } from "../../lib/forms";
import { formatWeek } from "../../charts";
import { ClassBadge, ProductHeader, RoleHint, useSkuParam } from "../product/common";
import { formatUnits } from "../product/format";
import { productKeys } from "../product/keys";
import { QUALITY_FLAGS, classInfo, flagLabel } from "../product/labels";
import { fieldText, parseNumberField, type NumberRule } from "../product/numbers";
import type { CatalogSku, InventoryPoint, ProductPatch } from "../product/types";
import { WeeklyHistoryChart } from "./charts/WeeklyHistoryChart";
import { SECTION, useCatalogSku, useSupplySettings } from "./shared";

export function SkuPage() {
  const sku = useSkuParam();
  const { org } = useOrg();
  const detail = useCatalogSku(sku);
  const supply = useSupplySettings();
  const currency = supply.data?.currency ?? null;

  const back = (
    <Link to={productPath(org.id, "data", "catalog")} className="sw-inline sw-inline--tight">
      <Icon name="chevronLeft" /> Catalogue
    </Link>
  );
  if (detail.isPending) return <LoadingState label={`Loading ${sku}…`} />;
  if (detail.isError) {
    return (
      <div className="sw-stack">
        {back}
        <ErrorState
          error={detail.error}
          title={`${sku} couldn't be loaded`}
          onRetry={() => void detail.refetch()}
        />
      </div>
    );
  }
  const item = detail.data;
  const info = classInfo(item.cls);
  return (
    <div className="sw-stack sw-stack--lg">
      {back}
      <ProductHeader
        title={item.sku}
        section={SECTION}
        eyebrow="SKU"
        description={item.description ?? undefined}
        actions={
          <Link to={`${productPath(org.id, "forecasts")}?q=${encodeURIComponent(item.sku)}`}>
            See its forecast
          </Link>
        }
      />
      <Panel title="Demand">
        <div className="sw-stack">
          <StatGrid>
            <Stat
              label="Demand class"
              value={<ClassBadge cls={item.cls} />}
              detail={info?.description}
            />
            <Stat
              label="Weeks of history"
              value={formatInteger(item.weeks)}
              detail={`${formatInteger(item.nonzero_weeks)} with sales`}
            />
            <Stat label="Units sold" value={formatUnits(item.total_units)} />
            <Stat
              label="Recent units / week"
              value={formatUnits(item.mean_recent)}
              detail="Average of the last 8 weeks"
            />
            <Stat
              label="Average gap between sales"
              value={item.adi === null ? "—" : formatNumber(item.adi, { digits: 2 })}
              unit="weeks"
              detail={
                item.cv2 === null
                  ? undefined
                  : `Size variability (CV²) ${formatNumber(item.cv2, { digits: 2 })}`
              }
            />
          </StatGrid>
          {item.quality_flags.length > 0 && (
            <div>
              <h3 className="sw-panel__title">Data quality</h3>
              <ul className="sw-list">
                {item.quality_flags.map((flag) => (
                  <li key={flag}>
                    <strong>{flagLabel(flag)}:</strong> {QUALITY_FLAGS[flag]?.description ?? ""}
                  </li>
                ))}
              </ul>
            </div>
          )}
          <WeeklyHistoryChart history={item.history} currency={currency} />
        </div>
      </Panel>
      <div className="sw-two-col">
        <ProductPanel item={item} currency={currency} />
        <StockPanel item={item} />
      </div>
    </div>
  );
}

function StockPanel({ item }: { item: CatalogSku }) {
  const snapshots = [...item.inventory].sort((a, b) => b.as_of.localeCompare(a.as_of));
  return (
    <Panel
      title="Stock"
      description="From your inventory uploads; the newest snapshot is used for orders."
    >
      <div className="sw-stack">
        <StatGrid>
          <Stat
            label="On hand"
            value={formatUnits(item.on_hand)}
            detail={
              item.inventory_as_of ? `As of ${formatWeek(item.inventory_as_of)}` : "No snapshot yet"
            }
          />
          <Stat label="On order" value={formatUnits(item.on_order)} />
        </StatGrid>
        {snapshots.length > 0 && (
          <DataTable<InventoryPoint>
            caption="Stock snapshots"
            columns={[
              {
                id: "as_of",
                header: "Counted on",
                rowHeader: true,
                cell: (p) => <time dateTime={p.as_of}>{formatWeek(p.as_of)}</time>,
              },
              {
                id: "on_hand",
                header: "On hand",
                numeric: true,
                cell: (p) => formatUnits(p.on_hand),
              },
              {
                id: "on_order",
                header: "On order",
                numeric: true,
                cell: (p) => formatUnits(p.on_order),
              },
            ]}
            rows={snapshots.slice(0, 10)}
            rowKey={(p) => p.as_of}
            density="compact"
          />
        )}
      </div>
    </Panel>
  );
}

type ProductField =
  | "description"
  | "unit_cost"
  | "unit_price"
  | "moq"
  | "case_pack"
  | "lead_time_mean_weeks"
  | "lead_time_cv";

const RULES: Record<Exclude<ProductField, "description">, NumberRule> = {
  unit_cost: { min: 0, minExclusive: true, max: 1e9, optional: true },
  unit_price: { min: 0, minExclusive: true, max: 1e9, optional: true },
  moq: { min: 1, max: 1_000_000, integer: true },
  case_pack: { min: 1, max: 1_000_000, integer: true },
  lead_time_mean_weeks: { min: 0, minExclusive: true, max: 52, optional: true },
  lead_time_cv: { min: 0, max: 3, optional: true },
};

/** The fields that changed, as a PATCH body; numbers already validated. */
export function productChanges(
  item: Pick<CatalogSku, ProductField | "active">,
  values: Record<Exclude<ProductField, "description">, number | null> & {
    description: string;
    active: boolean;
  },
): ProductPatch {
  const patch: ProductPatch = {};
  const description = values.description.trim() || null;
  if (description !== (item.description ?? null)) patch.description = description;
  for (const key of Object.keys(RULES) as (keyof typeof RULES)[]) {
    if (values[key] !== item[key]) patch[key] = values[key];
  }
  if (values.active !== item.active) patch.active = values.active;
  return patch;
}

function ProductPanel({ item, currency }: { item: CatalogSku; currency: string | null }) {
  const { org, can } = useOrg();
  const money = (v: number | null) =>
    v === null
      ? "Not set"
      : currency
        ? formatCurrency(v, currency)
        : formatNumber(v, { digits: 2 });
  if (!can("operate")) {
    return (
      <Panel title="Product settings">
        <div className="sw-stack">
          <DescriptionList
            items={[
              { term: "Unit cost", detail: money(item.unit_cost) },
              { term: "Unit price", detail: money(item.unit_price) },
              { term: "Minimum order quantity", detail: formatInteger(item.moq) },
              { term: "Case pack", detail: formatInteger(item.case_pack) },
              {
                term: "Lead time",
                detail:
                  item.lead_time_mean_weeks === null
                    ? "Organisation default"
                    : `${formatNumber(item.lead_time_mean_weeks, { digits: 1 })} weeks`,
              },
              {
                term: "Lead-time variability",
                detail:
                  item.lead_time_cv === null
                    ? "Organisation default"
                    : formatNumber(item.lead_time_cv, { digits: 2 }),
              },
              { term: "Active", detail: item.active ? "Yes" : "No" },
            ]}
          />
          <RoleHint capability="operate" what="edit product settings" />
        </div>
      </Panel>
    );
  }
  return <ProductForm key={`${org.id}-${item.sku}`} item={item} currency={currency} />;
}

function ProductForm({ item, currency }: { item: CatalogSku; currency: string | null }) {
  const { org } = useOrg();
  const toast = useToast();
  const queryClient = useQueryClient();
  const { formRef, fieldErrors, formError, summary, showErrors, showApiError } =
    useFormErrors<ProductField>();
  const [text, setText] = useState<Record<ProductField, string>>({
    description: item.description ?? "",
    unit_cost: fieldText(item.unit_cost),
    unit_price: fieldText(item.unit_price),
    moq: fieldText(item.moq),
    case_pack: fieldText(item.case_pack),
    lead_time_mean_weeks: fieldText(item.lead_time_mean_weeks),
    lead_time_cv: fieldText(item.lead_time_cv),
  });
  const [active, setActive] = useState(item.active);

  const save = useMutation({
    mutationFn: (patch: ProductPatch) =>
      unwrap(
        api.PATCH("/api/v1/orgs/{org_id}/products/{sku}", {
          params: { path: { org_id: org.id, sku: item.sku } },
          body: patch,
        }),
      ),
    onSuccess: async (product) => {
      queryClient.setQueryData<CatalogSku>(productKeys.catalogSku(org.id, item.sku), (old) =>
        old ? { ...old, ...product } : old,
      );
      await queryClient.invalidateQueries({ queryKey: productKeys.catalog(org.id) });
      toast.show({ tone: "success", title: "Product settings saved" });
    },
    onError: (error) => showApiError(error),
  });

  function submit(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    const errors: Partial<Record<ProductField, string>> = {};
    const values: Partial<Record<keyof typeof RULES, number | null>> = {};
    for (const key of Object.keys(RULES) as (keyof typeof RULES)[]) {
      const parsed = parseNumberField(text[key], RULES[key]);
      if (parsed.ok) values[key] = parsed.value;
      else errors[key] = parsed.message;
    }
    if (text.description.length > 500) errors.description = "Use at most 500 characters.";
    if (Object.keys(errors).length > 0) {
      showErrors(errors);
      return;
    }
    const patch = productChanges(item, {
      ...(values as Record<keyof typeof RULES, number | null>),
      description: text.description,
      active,
    });
    if (Object.keys(patch).length === 0) {
      toast.show({ tone: "info", title: "Nothing to save", description: "No setting changed." });
      return;
    }
    save.mutate(patch);
  }

  const field = (name: ProductField) => ({
    value: text[name],
    onChange: (event: { target: { value: string } }) =>
      setText((current) => ({ ...current, [name]: event.target.value })),
    error: fieldErrors[name],
  });
  const unit = currency ? ` (${currency})` : "";

  return (
    <Panel
      title="Product settings"
      description="Used for order proposals: rounding to the minimum order and case pack, costs, and how far ahead to cover."
    >
      <form
        ref={formRef}
        className="sw-stack"
        onSubmit={submit}
        noValidate
        aria-label="Product settings"
      >
        <ErrorSummary items={summary} />
        <TextField label="Description" optional maxLength={500} {...field("description")} />
        <div className="sw-form-row">
          <TextField
            label={`Unit cost${unit}`}
            optional
            inputMode="decimal"
            description="Without it, costs are simulated as 60% of the recent price."
            {...field("unit_cost")}
          />
          <TextField
            label={`Unit price${unit}`}
            optional
            inputMode="decimal"
            {...field("unit_price")}
          />
        </div>
        <div className="sw-form-row">
          <TextField label="Minimum order quantity" inputMode="numeric" {...field("moq")} />
          <TextField
            label="Case pack"
            inputMode="numeric"
            description="Orders round up to whole cases."
            {...field("case_pack")}
          />
        </div>
        <div className="sw-form-row">
          <TextField
            label="Lead time (weeks)"
            optional
            inputMode="decimal"
            description="Blank uses the organisation default."
            {...field("lead_time_mean_weeks")}
          />
          <TextField
            label="Lead-time variability (CV)"
            optional
            inputMode="decimal"
            description="0 means always on time; 0.5 is quite variable."
            {...field("lead_time_cv")}
          />
        </div>
        <Checkbox
          label="Active"
          description="Inactive SKUs are not forecast or ordered."
          checked={active}
          onChange={(event) => setActive(event.target.checked)}
        />
        <FormError error={formError} />
        <div>
          <Button type="submit" variant="primary" loading={save.isPending}>
            Save product settings
          </Button>
        </div>
      </form>
    </Panel>
  );
}
