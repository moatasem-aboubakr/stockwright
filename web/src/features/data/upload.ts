/**
 * File uploads with progress. `fetch` cannot report upload progress, so uploads use XMLHttpRequest with
 * the same rules as the shared API client (client.ts): same-origin cookies, the CSRF header, one retry
 * with a fresh token after `403 csrf_failed`, and errors turned into ApiError.
 */
import { API_PREFIX, CSRF_HEADER, refreshCsrfToken } from "../../api/client";
import { getCsrfToken } from "../../api/csrf";
import { apiErrorFrom, networkError } from "../../api/errors";
import type { UploadKind, UploadView } from "../product/types";

export interface UploadProgress {
  loaded: number;
  /** Null when the browser can't tell the total size. */
  total: number | null;
}

export interface UploadOutcome {
  upload: UploadView;
  /** False when the same bytes were uploaded before (the server answers 200 with that upload). */
  created: boolean;
}

/** File names the server accepts (it checks again, by content as well as name). */
export function acceptedFileName(name: string): boolean {
  const lower = name.toLowerCase();
  return lower.endsWith(".csv") || lower.endsWith(".csv.gz");
}

interface RawResponse {
  status: number;
  statusText: string;
  text: string;
  headers: Headers;
}

function parseHeaders(raw: string): Headers {
  const headers = new Headers();
  for (const line of raw.trim().split(/[\r\n]+/)) {
    const index = line.indexOf(":");
    if (index <= 0) continue;
    try {
      headers.append(line.slice(0, index).trim(), line.slice(index + 1).trim());
    } catch {
      // Ignore header names the Headers class rejects.
    }
  }
  return headers;
}

function send(
  url: string,
  body: FormData,
  token: string | null,
  onProgress: ((progress: UploadProgress) => void) | undefined,
  signal: AbortSignal | undefined,
): Promise<RawResponse> {
  return new Promise((resolve, reject) => {
    const xhr = new XMLHttpRequest();
    xhr.open("POST", url);
    xhr.setRequestHeader("Accept", "application/json");
    if (token) xhr.setRequestHeader(CSRF_HEADER, token);
    xhr.upload.onprogress = (event) => {
      onProgress?.({ loaded: event.loaded, total: event.lengthComputable ? event.total : null });
    };
    xhr.onload = () => {
      resolve({
        status: xhr.status,
        statusText: xhr.statusText,
        text: xhr.responseText,
        headers: parseHeaders(xhr.getAllResponseHeaders()),
      });
    };
    xhr.onerror = () => reject(networkError(new Error("upload failed")));
    xhr.onabort = () => reject(new DOMException("The upload was cancelled.", "AbortError"));
    if (signal) {
      if (signal.aborted) {
        reject(new DOMException("The upload was cancelled.", "AbortError"));
        return;
      }
      signal.addEventListener("abort", () => xhr.abort(), { once: true });
    }
    xhr.send(body);
  });
}

function parseBody(text: string): unknown {
  if (!text) return undefined;
  try {
    return JSON.parse(text) as unknown;
  } catch {
    return text;
  }
}

function isCsrfFailure(raw: RawResponse, body: unknown): boolean {
  return (
    raw.status === 403 &&
    typeof body === "object" &&
    body !== null &&
    (body as { error?: { code?: unknown } }).error?.code === "csrf_failed"
  );
}

/** POST /orgs/{org_id}/uploads as multipart form data, reporting progress; throws ApiError on failure. */
export async function sendUpload(
  orgId: string,
  kind: UploadKind,
  file: File,
  options: { onProgress?: (progress: UploadProgress) => void; signal?: AbortSignal } = {},
): Promise<UploadOutcome> {
  const url = `${window.location.origin}${API_PREFIX}/orgs/${encodeURIComponent(orgId)}/uploads`;
  const form = () => {
    const data = new FormData();
    data.append("kind", kind);
    data.append("file", file, file.name);
    return data;
  };
  let raw = await send(url, form(), getCsrfToken(), options.onProgress, options.signal);
  let body = parseBody(raw.text);
  if (isCsrfFailure(raw, body)) {
    const fresh = await refreshCsrfToken();
    if (fresh) {
      raw = await send(url, form(), fresh, options.onProgress, options.signal);
      body = parseBody(raw.text);
    }
  }
  if (raw.status < 200 || raw.status >= 300) {
    const status = raw.status >= 200 && raw.status <= 599 ? raw.status : 502;
    throw apiErrorFrom(
      new Response(null, { status, statusText: raw.statusText, headers: raw.headers }),
      body,
    );
  }
  return { upload: body as UploadView, created: raw.status === 201 };
}
