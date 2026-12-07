/**
 * The catalogue: search, demand-class filter, server-side sorting and paging (state kept in the URL so
 * it survives reloads and can be shared), with a recent-history sparkline per SKU.
 */
import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState, type RefObject } from "react";
import { Link, useSearchParams } from "react-router";

import { api, unwrap } from "../../api/client";
import { productPath } from "../../app/routes";
import { useOrg } from "../../auth/OrgContext";
import { Badge } from "../../components/Badge";
import { SelectField, TextField } from "../../components/Field";
import { Panel } from "../../components/Page";
import { Pagination } from "../../components/Pagination";
import { DataTable, type Column, type SortState } from "../../components/Table";
import { formatWeek } from "../../charts";
import { ClassBadge, ProductHeader } from "../product/common";
import { formatUnits } from "../product/format";
import { productKeys } from "../product/keys";
import {
  CLASS_INFO,
  DEMAND_CLASSES,
  QUALITY_FLAGS,
  flagLabel,
  type DemandClass,
} from "../product/labels";
import type { CatalogItem } from "../product/types";
import { Sparkline } from "./charts/Sparkline";
import { DataNav, SECTION, useCatalogSku } from "./shared";

export const CATALOG_PAGE_SIZE = 25;
const SORTABLE = { sku: "sku", total: "total", recent: "recent" } as const;
type SortKey = keyof typeof SORTABLE;

function isClass(value: string | null): value is DemandClass {
  return value !== null && (DEMAND_CLASSES as readonly string[]).includes(value);
}

/** "-total" <-> { columnId: "total", direction: "descending" }. */
export function sortFromParam(param: string | null): SortState {
  const value = param ?? "sku";
  const descending = value.startsWith("-");
  const key = descending ? value.slice(1) : value;
  return {
    columnId: key in SORTABLE ? key : "sku",
    direction: descending ? "descending" : "ascending",
  };
}

export function sortToParam(sort: SortState): string {
  const key: SortKey = sort.columnId in SORTABLE ? (sort.columnId as SortKey) : "sku";
  return sort.direction === "descending" ? `-${SORTABLE[key]}` : SORTABLE[key];
}

/** Waits until the element is near the viewport (or immediately where IntersectionObserver is missing). */
function useNearViewport<T extends Element>(): [RefObject<T | null>, boolean] {
  const ref = useRef<T>(null);
  const [visible, setVisible] = useState(() => typeof IntersectionObserver === "undefined");
  useEffect(() => {
    const element = ref.current;
    if (visible || !element || typeof IntersectionObserver === "undefined") return undefined;
    const observer = new IntersectionObserver(
      (entries) => {
        if (entries.some((entry) => entry.isIntersecting)) {
          setVisible(true);
          observer.disconnect();
        }
      },
      { rootMargin: "200px" },
    );
    observer.observe(element);
    return () => observer.disconnect();
  }, [visible]);
  return [ref, visible];
}

function HistoryCell({ sku }: { sku: string }) {
  const [ref, visible] = useNearViewport<HTMLSpanElement>();
  const detail = useCatalogSku(sku, visible);
  return (
    <span ref={ref} className="sw-sparkline-cell">
      {detail.data ? (
        <Sparkline history={detail.data.history} />
      ) : detail.isError ? (
        <span className="sw-muted sw-text-sm">Unavailable</span>
      ) : (
        <span className="sw-muted sw-text-sm" aria-label="Loading history">
          …
        </span>
      )}
    </span>
  );
}

export function CatalogPage() {
  const { org } = useOrg();
  const [params, setParams] = useSearchParams();
  const q = params.get("q") ?? "";
  const clsParam = params.get("cls");
  const cls = isClass(clsParam) ? clsParam : null;
  const sort = sortFromParam(params.get("sort"));
  const page = Math.max(0, Number.parseInt(params.get("page") ?? "0", 10) || 0);
  const offset = page * CATALOG_PAGE_SIZE;
  const [search, setSearch] = useState(q);

  function update(changes: Record<string, string | null>, resetPage = true) {
    setParams(
      (current) => {
        const next = new URLSearchParams(current);
        for (const [key, value] of Object.entries(changes)) {
          if (value === null || value === "") next.delete(key);
          else next.set(key, value);
        }
        if (resetPage) next.delete("page");
        return next;
      },
      { replace: true },
    );
  }

  // Search as the person types, after a short pause.
  useEffect(() => {
    if (search.trim() === q) return undefined;
    const timer = window.setTimeout(() => update({ q: search.trim() }), 300);
    return () => window.clearTimeout(timer);
    // `update` only closes over setParams, which is stable.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [search, q]);

  const sortParam = sortToParam(sort);
  const list = useQuery({
    queryKey: productKeys.catalogList(org.id, {
      q,
      cls,
      sort: sortParam,
      offset,
      limit: CATALOG_PAGE_SIZE,
    }),
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/orgs/{org_id}/catalog", {
          params: {
            path: { org_id: org.id },
            query: {
              ...(q ? { q } : {}),
              ...(cls ? { cls } : {}),
              sort: sortParam,
              offset,
              limit: CATALOG_PAGE_SIZE,
            },
          },
        }),
      ),
    placeholderData: (previous) => previous,
  });

  const columns: Column<CatalogItem>[] = [
    {
      id: "sku",
      header: "SKU",
      rowHeader: true,
      sortValue: (i) => i.sku,
      cell: (i) => (
        <span className="sw-cell-stack">
          <Link to={productPath(org.id, "data", "catalog", i.sku)}>{i.sku}</Link>
          {i.description && (
            <span className="sw-muted sw-text-sm sw-truncate" title={i.description}>
              {i.description}
            </span>
          )}
        </span>
      ),
    },
    { id: "class", header: "Demand class", cell: (i) => <ClassBadge cls={i.cls} /> },
    { id: "history", header: "Last 52 weeks", cell: (i) => <HistoryCell sku={i.sku} /> },
    {
      id: "total",
      header: "Units sold",
      numeric: true,
      sortValue: (i) => i.total_units,
      cell: (i) => formatUnits(i.total_units),
    },
    {
      id: "recent",
      header: "Recent units / week",
      numeric: true,
      sortValue: (i) => i.mean_recent,
      cell: (i) => formatUnits(i.mean_recent),
    },
    {
      id: "last",
      header: "Last sale",
      cell: (i) =>
        i.last_sale_week ? (
          <time dateTime={i.last_sale_week}>{formatWeek(i.last_sale_week)}</time>
        ) : (
          <span className="sw-muted">Never</span>
        ),
    },
    { id: "onhand", header: "On hand", numeric: true, cell: (i) => formatUnits(i.on_hand) },
    {
      id: "flags",
      header: "Data quality",
      cell: (i) =>
        i.quality_flags.length === 0 ? (
          <span className="sw-muted">No issues</span>
        ) : (
          <span className="sw-flags">
            {i.quality_flags.map((flag) => (
              <Badge key={flag} tone={flag === "inactive" ? "neutral" : "warning"}>
                <abbr className="sw-class-badge__abbr" title={QUALITY_FLAGS[flag]?.description}>
                  {flagLabel(flag)}
                </abbr>
              </Badge>
            ))}
          </span>
        ),
    },
  ];

  return (
    <div className="sw-stack sw-stack--lg">
      <ProductHeader
        title="Catalogue"
        section={SECTION}
        description="Every SKU with its demand pattern, history and data-quality flags."
      />
      <DataNav />
      <Panel>
        <div className="sw-stack">
          <form
            className="sw-toolbar"
            role="search"
            aria-label="Catalogue"
            onSubmit={(event) => {
              event.preventDefault();
              update({ q: search.trim() });
            }}
          >
            <TextField
              className="sw-toolbar__grow"
              label="Search SKU or description"
              type="search"
              value={search}
              maxLength={100}
              onChange={(event) => setSearch(event.target.value)}
            />
            <SelectField
              label="Demand class"
              options={[
                { value: "", label: "All classes" },
                ...DEMAND_CLASSES.map((c) => ({ value: c, label: CLASS_INFO[c].label })),
              ]}
              value={cls ?? ""}
              onChange={(event) => update({ cls: event.target.value || null })}
            />
          </form>
          <details>
            <summary>What do the demand classes mean?</summary>
            <ul className="sw-list">
              {DEMAND_CLASSES.map((c) => (
                <li key={c}>
                  <strong>{CLASS_INFO[c].label}:</strong> {CLASS_INFO[c].description}
                </li>
              ))}
            </ul>
          </details>
          <DataTable
            caption={
              q || cls
                ? `SKUs matching ${[q && `“${q}”`, cls && CLASS_INFO[cls].label.toLowerCase()].filter(Boolean).join(", ")}`
                : "All SKUs"
            }
            columns={columns}
            rows={list.data?.items}
            rowKey={(i) => i.sku}
            loading={list.isPending}
            error={list.error}
            onRetry={() => void list.refetch()}
            sort={sort}
            onSortChange={(next) =>
              update({ sort: sortToParam(next) === "sku" ? null : sortToParam(next) })
            }
            empty={
              q || cls
                ? "No SKU matches these filters."
                : "No SKUs yet. Upload order lines or products first."
            }
          />
          <Pagination
            label="Catalogue pagination"
            hasPrevious={page > 0}
            hasNext={list.data !== undefined && offset + CATALOG_PAGE_SIZE < list.data.total}
            onPrevious={() => update({ page: page > 1 ? String(page - 1) : null }, false)}
            onNext={() => update({ page: String(page + 1) }, false)}
            range={
              list.data
                ? {
                    from: list.data.total === 0 ? 0 : offset + 1,
                    to: Math.min(offset + CATALOG_PAGE_SIZE, list.data.total),
                    total: list.data.total,
                  }
                : undefined
            }
            pending={list.isPlaceholderData}
          />
        </div>
      </Panel>
    </div>
  );
}
