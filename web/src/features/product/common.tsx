/** Building blocks shared by the product screens. */
import { useQuery } from "@tanstack/react-query";
import { useId, useState, type ReactNode } from "react";
import { NavLink, useLocation, useParams } from "react-router";

import { api, unwrap } from "../../api/client";
import { apiErrorFrom } from "../../api/errors";
import { queryKeys } from "../../api/queryKeys";
import { useMe } from "../../auth/AuthContext";
import { useOrg } from "../../auth/OrgContext";
import { CAPABILITY_MIN_ROLE, ROLE_LABELS, type Capability } from "../../auth/roles";
import { Badge } from "../../components/Badge";
import { PageHeader, usePageTitle } from "../../components/Page";
import { classInfo } from "./labels";

import "./product.css";

/** The page's <h1> plus the document title ("Uploads · Data · Acme · Stockwright"). */
export function ProductHeader({
  title,
  section,
  description,
  actions,
  eyebrow,
}: {
  title: string;
  /** The product area, used in the document title and as the eyebrow when none is given. */
  section: string;
  description?: ReactNode;
  actions?: ReactNode;
  eyebrow?: ReactNode;
}) {
  const { org } = useOrg();
  usePageTitle(title, title === section ? null : section, org.name);
  return (
    <PageHeader
      eyebrow={eyebrow ?? (title === section ? undefined : section)}
      title={title}
      description={description}
      actions={actions}
    />
  );
}

/** Secondary navigation between the sub-pages of one product area. */
export function SubNav({
  label,
  items,
}: {
  label: string;
  items: readonly { to: string; label: string; end?: boolean }[];
}) {
  return (
    <nav className="sw-subnav" aria-label={label}>
      <ul className="sw-subnav__list">
        {items.map((item) => (
          <li key={item.to}>
            <NavLink
              to={item.to}
              end={item.end}
              className={({ isActive }) =>
                isActive ? "sw-subnav__link sw-subnav__link--active" : "sw-subnav__link"
              }
            >
              {item.label}
            </NavLink>
          </li>
        ))}
      </ul>
    </nav>
  );
}

/** "Analysts and above can upload data." Shown in place of an action the role can't take. */
export function RoleHint({ capability, what }: { capability: Capability; what: string }) {
  const minimum = CAPABILITY_MIN_ROLE[capability];
  return (
    <p className="sw-role-hint">
      {ROLE_LABELS[minimum]}s{minimum === "owner" ? "" : " and above"} can {what}.
    </p>
  );
}

/** The demand-class badge (text label; colour only reinforces it), with the class meaning as a title. */
export function ClassBadge({ cls }: { cls: string | null | undefined }) {
  const info = classInfo(cls);
  if (!info) return <span className="sw-muted">Unclassified</span>;
  return (
    <Badge tone={info.tone} className="sw-class-badge">
      <abbr title={info.description} className="sw-class-badge__abbr">
        {info.label}
      </abbr>
    </Badge>
  );
}

/** Display names of the organisation's members, for "created by" and "approved by" columns. */
export function useMemberNames(): {
  nameOf: (userId: string | null | undefined) => string;
  /** Admins and owners other than the signed-in member; null until the member list has loaded. */
  otherDeciders: number | null;
} {
  const { org } = useOrg();
  const me = useMe();
  const members = useQuery({
    queryKey: queryKeys.members(org.id),
    queryFn: () =>
      unwrap(api.GET("/api/v1/orgs/{org_id}/members", { params: { path: { org_id: org.id } } })),
  });
  return {
    nameOf: (userId) => {
      if (!userId) return "Stockwright (automatic)";
      if (userId === me.user.id) return "You";
      return members.data?.find((m) => m.user_id === userId)?.display_name ?? "A former member";
    },
    otherDeciders: members.data
      ? members.data.filter(
          (m) => m.user_id !== me.user.id && (m.role === "owner" || m.role === "admin"),
        ).length
      : null,
  };
}

/** Offset paging state for a list endpoint. */
export function usePaging(limit: number) {
  const [offset, setOffset] = useState(0);
  return {
    offset,
    limit,
    reset: () => setOffset(0),
    setOffset,
    pagination: (total: number | undefined, pending: boolean) => ({
      hasPrevious: offset > 0,
      hasNext: total !== undefined && offset + limit < total,
      onPrevious: () => setOffset((o) => Math.max(0, o - limit)),
      onNext: () => setOffset((o) => o + limit),
      range:
        total !== undefined
          ? { from: total === 0 ? 0 : offset + 1, to: Math.min(offset + limit, total), total }
          : undefined,
      pending,
    }),
  };
}

/** Save a Blob as a file through a temporary object URL. */
export function saveBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  document.body.append(link);
  link.click();
  link.remove();
  window.setTimeout(() => URL.revokeObjectURL(url), 10_000);
}

/** "attachment; filename=po-2026-12-07.csv" -> the file name, without path separators. */
export function filenameFromDisposition(header: string | null, fallback: string): string {
  const match = header ? /filename\*?=(?:UTF-8'')?"?([^";]+)"?/i.exec(header) : null;
  if (!match?.[1]) return fallback;
  try {
    return decodeURIComponent(match[1]).replace(/[/\\]/g, "_");
  } catch {
    return fallback;
  }
}

/** Download a cookie-authenticated GET endpoint as a file; throws ApiError on failure. */
export async function downloadFrom(
  request: Promise<{ data?: unknown; error?: unknown; response: Response }>,
  fallbackName: string,
): Promise<string> {
  const { data, error, response } = await request;
  if (!response.ok || !(data instanceof Blob)) throw apiErrorFrom(response, error);
  const name = filenameFromDisposition(response.headers.get("content-disposition"), fallbackName);
  saveBlob(data, name);
  return name;
}

/** A labelled native progress bar; the value text is always visible. */
export function ProgressBar({
  label,
  value,
  max,
  valueText,
}: {
  label: string;
  value: number | null;
  max: number;
  valueText: string;
}) {
  const id = useId();
  return (
    <div className="sw-progressbar">
      <div className="sw-progressbar__header">
        <span id={`progress${id}`}>{label}</span>
        <span className="sw-num sw-muted">{valueText}</span>
      </div>
      <progress
        aria-labelledby={`progress${id}`}
        aria-valuetext={valueText}
        max={max}
        {...(value === null ? {} : { value: Math.min(max, Math.max(0, value)) })}
      />
    </div>
  );
}

/**
 * The SKU in the current URL. SKU routes end in `:sku`, and links encode the SKU exactly once with
 * encodeURIComponent (see productPath). react-router's own `params.sku` is lossy: it decodes every escape
 * except "%2F", so a SKU "A/B" and a SKU that literally contains "A%2FB" both arrive as "A%2FB". The raw
 * last path segment is decoded here instead, once, which is the exact inverse of the encoding.
 */
export function useSkuParam(): string {
  const { sku } = useParams();
  const { pathname } = useLocation();
  return skuFromPathname(pathname, sku);
}

/** Decode the last segment of a still-encoded pathname (the `:sku` segment), exactly once. */
export function skuFromPathname(pathname: string, fallback?: string): string {
  const raw = pathname.replace(/\/+$/, "").split("/").at(-1) ?? "";
  try {
    return decodeURIComponent(raw);
  } catch {
    // A malformed escape typed into the address bar: show what react-router matched rather than fail.
    return fallback ?? raw;
  }
}
