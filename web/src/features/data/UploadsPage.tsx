/** Uploads: send a CSV (with progress) and see the server's validation report; the list of uploads. */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useEffect, useRef, useState, type SubmitEvent } from "react";
import { Link, useSearchParams } from "react-router";

import { api, unwrap } from "../../api/client";
import { isApiError } from "../../api/errors";
import { productPath } from "../../app/routes";
import { useOrg } from "../../auth/OrgContext";
import { Alert } from "../../components/Alert";
import { Badge } from "../../components/Badge";
import { Button, ButtonLink } from "../../components/Button";
import { DateTime } from "../../components/DateTime";
import { Field, SelectField } from "../../components/Field";
import { ErrorSummary } from "../../components/ErrorSummary";
import { FormError } from "../../components/FormError";
import { Panel } from "../../components/Page";
import { Pagination } from "../../components/Pagination";
import { DataTable, type Column } from "../../components/Table";
import { useToast } from "../../components/ToastContext";
import { formatInteger, formatPercent } from "../../lib/format";
import { useFormErrors } from "../../lib/forms";
import { PlanLimitNotice } from "../settings/PlanLimitNotice";
import { ProductHeader, ProgressBar, RoleHint, usePaging } from "../product/common";
import { formatBytes } from "../product/format";
import { productKeys } from "../product/keys";
import { UPLOAD_KINDS, UPLOAD_STATUS, isUploadActive, uploadKindLabel } from "../product/labels";
import type { UploadKind, UploadView } from "../product/types";
import { POLL_MS } from "../product/jobs";
import { DataNav, SECTION } from "./shared";
import { acceptedFileName, sendUpload, type UploadOutcome, type UploadProgress } from "./upload";
import { UploadReport } from "./UploadReport";

const PAGE_SIZE = 20;

function isKind(value: string | null): value is UploadKind {
  return value === "orders" || value === "products" || value === "inventory";
}

export function UploadsPage() {
  const { can } = useOrg();
  return (
    <div className="sw-stack sw-stack--lg">
      <ProductHeader
        title="Uploads"
        section={SECTION}
        description="Order lines, products and stock counts as CSV. Every row is checked; rows that fail are held back with a reason, never silently dropped."
      />
      <DataNav />
      {can("operate") ? (
        <UploadPanel />
      ) : (
        <Panel title="Upload a file">
          <RoleHint capability="operate" what="upload data" />
        </Panel>
      )}
      <UploadList />
    </div>
  );
}

function UploadPanel() {
  const { org } = useOrg();
  const toast = useToast();
  const queryClient = useQueryClient();
  const [params] = useSearchParams();
  const initialKind = params.get("kind");
  const [kind, setKind] = useState<UploadKind>(isKind(initialKind) ? initialKind : "orders");
  const [file, setFile] = useState<File | null>(null);
  const [progress, setProgress] = useState<UploadProgress | null>(null);
  const [outcome, setOutcome] = useState<UploadOutcome | null>(null);
  const fileRef = useRef<HTMLInputElement>(null);
  const { formRef, fieldErrors, formError, summary, showErrors, showApiError, clearErrors } =
    useFormErrors<"file" | "kind">();

  // The organisation this panel is showing now, or null once it has unmounted. An upload can finish after
  // the member switched organisation: its result is cached under the organisation it was sent to, and
  // shown (report, link, toast) only if that organisation is still the one on screen.
  const liveOrgId = useRef<string | null>(org.id);
  useEffect(() => {
    liveOrgId.current = org.id;
    return () => {
      liveOrgId.current = null;
    };
  }, [org.id]);

  const upload = useMutation({
    mutationFn: (input: { orgId: string; kind: UploadKind; file: File }) =>
      sendUpload(input.orgId, input.kind, input.file, { onProgress: setProgress }),
    onSuccess: async (result, input) => {
      queryClient.setQueryData(productKeys.upload(input.orgId, result.upload.id), result.upload);
      const invalidated = queryClient.invalidateQueries({
        queryKey: productKeys.uploads(input.orgId),
      });
      if (liveOrgId.current !== input.orgId) return;
      setOutcome(result);
      setFile(null);
      if (fileRef.current) fileRef.current.value = "";
      await invalidated;
      toast.show({
        tone: "success",
        title: result.created ? "File uploaded" : "Already uploaded",
        description: result.created
          ? "Validation runs in the background."
          : "These exact bytes were uploaded before; showing that upload.",
      });
    },
    onError: (error, input) => {
      if (liveOrgId.current !== input.orgId) return;
      setProgress(null);
      showApiError(error, { file: "file", kind: "kind" });
    },
  });

  // Follow the latest upload until the worker has validated it.
  const current = useQuery({
    queryKey: productKeys.upload(org.id, outcome?.upload.id ?? ""),
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/orgs/{org_id}/uploads/{upload_id}", {
          params: { path: { org_id: org.id, upload_id: outcome?.upload.id ?? "" } },
        }),
      ),
    enabled: outcome !== null,
    initialData: outcome?.upload,
    refetchInterval: (q) => (isUploadActive(q.state.data?.status) ? POLL_MS : false),
  });

  function submit(event: SubmitEvent<HTMLFormElement>) {
    event.preventDefault();
    clearErrors();
    if (!file) {
      showErrors({ file: "Choose a CSV file to upload." });
      return;
    }
    if (!acceptedFileName(file.name)) {
      showErrors({ file: "Upload a .csv file or a gzip-compressed .csv.gz file." });
      return;
    }
    if (file.size === 0) {
      showErrors({ file: "This file is empty." });
      return;
    }
    setOutcome(null);
    setProgress({ loaded: 0, total: file.size });
    upload.mutate({ orgId: org.id, kind, file });
  }

  const description = UPLOAD_KINDS.find((k) => k.value === kind)?.description;
  const shown = current.data ?? outcome?.upload;

  return (
    <Panel
      title="Upload a file"
      description={
        <>
          UTF-8 CSV or .csv.gz, using the column names of the{" "}
          <Link to={productPath(org.id, "onboarding")}>templates</Link>. Uploading the same file
          twice is safe.
        </>
      }
    >
      <form
        ref={formRef}
        className="sw-stack"
        onSubmit={submit}
        noValidate
        aria-label="Upload a file"
      >
        <ErrorSummary items={summary} />
        <div className="sw-form-row">
          <SelectField
            label="What's in the file"
            description={description}
            options={UPLOAD_KINDS.map((k) => ({ value: k.value, label: k.label }))}
            value={kind}
            onChange={(event) => {
              if (isKind(event.target.value)) setKind(event.target.value);
            }}
            error={fieldErrors.kind}
            disabled={upload.isPending}
          />
          <Field
            label="File"
            description="A .csv or gzip-compressed .csv.gz file."
            error={fieldErrors.file}
          >
            {(control) => (
              <input
                ref={fileRef}
                type="file"
                className="sw-file-input"
                accept=".csv,.gz,text/csv,application/gzip"
                disabled={upload.isPending}
                onChange={(event) => setFile(event.target.files?.[0] ?? null)}
                {...control}
              />
            )}
          </Field>
        </div>
        {upload.isPending && progress && (
          <ProgressBar
            label={`Uploading ${file?.name ?? "file"}`}
            value={progress.total ? progress.loaded : null}
            max={progress.total ?? 1}
            valueText={
              progress.total
                ? `${formatPercent(progress.loaded / progress.total, { digits: 0 })} of ${formatBytes(progress.total)}`
                : formatBytes(progress.loaded)
            }
          />
        )}
        {isApiError(formError, "plan_limit_exceeded") ? (
          <PlanLimitNotice error={formError} />
        ) : (
          <FormError error={formError} title="The upload didn't go through" />
        )}
        <div className="sw-inline">
          <Button type="submit" variant="primary" loading={upload.isPending}>
            Upload
          </Button>
        </div>
      </form>
      {shown && (
        <section className="sw-stack" aria-labelledby="latest-upload-title">
          <h3 id="latest-upload-title" className="sw-panel__title">
            {shown.filename}:{" "}
            <Badge tone={UPLOAD_STATUS[shown.status].tone}>
              {UPLOAD_STATUS[shown.status].label}
            </Badge>
          </h3>
          <UploadReport upload={shown} />
          <div>
            <ButtonLink to={productPath(org.id, "data", "uploads", shown.id)} size="sm">
              Open the full report
            </ButtonLink>
          </div>
        </section>
      )}
    </Panel>
  );
}

function UploadList() {
  const { org } = useOrg();
  const paging = usePaging(PAGE_SIZE);
  const list = useQuery({
    queryKey: productKeys.uploadList(org.id, paging.offset),
    queryFn: () =>
      unwrap(
        api.GET("/api/v1/orgs/{org_id}/uploads", {
          params: { path: { org_id: org.id }, query: { offset: paging.offset, limit: PAGE_SIZE } },
        }),
      ),
    placeholderData: (previous) => previous,
    refetchInterval: (q) =>
      q.state.data?.items.some((u) => isUploadActive(u.status)) ? POLL_MS : false,
  });

  const columns: Column<UploadView>[] = [
    {
      id: "file",
      header: "File",
      rowHeader: true,
      cell: (u) => (
        <Link
          to={productPath(org.id, "data", "uploads", u.id)}
          className="sw-truncate"
          title={u.filename}
        >
          {u.filename}
        </Link>
      ),
    },
    { id: "kind", header: "Contents", cell: (u) => uploadKindLabel(u.kind) },
    {
      id: "status",
      header: "Status",
      cell: (u) => (
        <Badge tone={UPLOAD_STATUS[u.status].tone}>{UPLOAD_STATUS[u.status].label}</Badge>
      ),
    },
    {
      id: "accepted",
      header: "Accepted",
      numeric: true,
      cell: (u) => formatInteger(u.rows_accepted),
    },
    {
      id: "held",
      header: "Held back",
      numeric: true,
      cell: (u) => formatInteger(u.rows_quarantined),
    },
    { id: "size", header: "Size", numeric: true, cell: (u) => formatBytes(u.size_bytes) },
    {
      id: "uploaded",
      header: "Uploaded",
      cell: (u) => <DateTime value={u.created_at} mode="relative" />,
    },
  ];

  return (
    <Panel title="All uploads">
      <div className="sw-stack">
        {list.data?.items.length === 0 && (
          <Alert tone="info">
            No uploads yet. Start with your order history; products and a stock count come next.
          </Alert>
        )}
        <DataTable
          caption="Uploads, newest first"
          columns={columns}
          rows={list.data?.items}
          rowKey={(u) => u.id}
          loading={list.isPending}
          error={list.error}
          onRetry={() => void list.refetch()}
          empty="No uploads yet."
        />
        <Pagination
          label="Uploads pagination"
          {...paging.pagination(list.data?.total, list.isPlaceholderData)}
        />
      </div>
    </Panel>
  );
}
