/**
 * Typed errors for the API error envelope (ARCHITECTURE §5):
 * `{"error": {"code": "snake_case", "message": "human readable", "details": {...}?}}`.
 */

import { formatDuration } from "../lib/format";

export type ErrorKind =
  /** The request never reached the API (offline, DNS, CORS, aborted). */
  | "network"
  /** No session, or it expired: the app sends the user to sign-in. */
  | "unauthenticated"
  /** The session is waiting for its second factor. */
  | "mfa_required"
  /** Any other 401, e.g. wrong password or invalid code: shown on the form. */
  | "credentials"
  | "forbidden"
  | "plan_limit"
  | "not_found"
  | "conflict"
  | "gone"
  | "validation"
  | "rate_limited"
  | "unavailable"
  | "server"
  | "client";

export type ErrorDetails = Readonly<Record<string, unknown>>;

export class ApiError extends Error {
  override readonly name = "ApiError";
  readonly status: number;
  readonly code: string;
  readonly details: ErrorDetails;
  readonly requestId: string | null;
  readonly retryAfterSeconds: number | null;

  constructor(init: {
    status: number;
    code: string;
    message: string;
    details?: ErrorDetails | undefined;
    requestId?: string | null | undefined;
    retryAfterSeconds?: number | null | undefined;
    cause?: unknown;
  }) {
    super(init.message, init.cause === undefined ? undefined : { cause: init.cause });
    this.status = init.status;
    this.code = init.code;
    this.details = init.details ?? {};
    this.requestId = init.requestId ?? null;
    this.retryAfterSeconds = init.retryAfterSeconds ?? null;
  }

  get kind(): ErrorKind {
    const { status, code } = this;
    if (status === 0) return "network";
    if (status === 401) {
      if (code === "mfa_required") return "mfa_required";
      if (code === "not_authenticated") return "unauthenticated";
      return "credentials";
    }
    if (status === 403) return code === "plan_limit_exceeded" ? "plan_limit" : "forbidden";
    if (status === 404) return "not_found";
    if (status === 409) return "conflict";
    if (status === 410) return "gone";
    if (status === 400 || status === 422) return "validation";
    if (status === 429) return "rate_limited";
    if (status === 503) return "unavailable";
    if (status >= 500) return "server";
    return "client";
  }

  /**
   * Field-level messages from a 422 `validation_error` (`details.errors[].loc` like `["body", "email"]`),
   * keyed by the top-level field name. The first message per field wins.
   */
  fieldErrors(): Record<string, string> {
    const result: Record<string, string> = {};
    const errors = this.details.errors;
    if (this.code !== "validation_error" || !Array.isArray(errors)) return result;
    const entries: readonly unknown[] = errors;
    for (const entry of entries) {
      if (typeof entry !== "object" || entry === null) continue;
      const { loc, msg } = entry as { loc?: unknown; msg?: unknown };
      if (!Array.isArray(loc) || typeof msg !== "string") continue;
      const path = loc.map(String).filter((part) => part !== "body");
      const field = path[0];
      if (field !== undefined && !(field in result)) result[field] = sentence(msg);
    }
    return result;
  }
}

function sentence(text: string): string {
  const trimmed = text.trim();
  if (!trimmed) return trimmed;
  const capitalised = trimmed.charAt(0).toUpperCase() + trimmed.slice(1);
  return /[.!?]$/.test(capitalised) ? capitalised : `${capitalised}.`;
}

export function isApiError(error: unknown, code?: string): error is ApiError {
  return error instanceof ApiError && (code === undefined || error.code === code);
}

function parseRetryAfter(header: string | null, details: ErrorDetails): number | null {
  const fromDetails = details.retry_after_seconds;
  if (typeof fromDetails === "number" && Number.isFinite(fromDetails)) return fromDetails;
  if (header === null) return null;
  const seconds = Number(header);
  if (Number.isFinite(seconds)) return seconds;
  const date = Date.parse(header);
  return Number.isNaN(date) ? null : Math.max(0, (date - Date.now()) / 1000);
}

/** Build an ApiError from a non-2xx response and its already-parsed body (JSON object, text or nothing). */
export function apiErrorFrom(response: Response, body: unknown): ApiError {
  let code = `http_${response.status}`;
  let message = response.statusText || "The request failed.";
  let details: ErrorDetails = {};
  if (typeof body === "object" && body !== null && "error" in body) {
    const envelope = body.error;
    if (typeof envelope === "object" && envelope !== null) {
      const e = envelope as { code?: unknown; message?: unknown; details?: unknown };
      if (typeof e.code === "string") code = e.code;
      if (typeof e.message === "string") message = e.message;
      if (typeof e.details === "object" && e.details !== null) details = e.details as ErrorDetails;
    }
  }
  return new ApiError({
    status: response.status,
    code,
    message,
    details,
    requestId: response.headers.get("x-request-id"),
    retryAfterSeconds: parseRetryAfter(response.headers.get("retry-after"), details),
  });
}

export function networkError(cause: unknown): ApiError {
  return new ApiError({
    status: 0,
    code: "network_error",
    message: "Can't reach Stockwright. Check your connection and try again.",
    cause,
  });
}

/**
 * The sentence to show a person for any thrown value. Server messages are written for people and are
 * used as-is, except where the app knows better (waits, outages, internal errors).
 */
export function userMessage(error: unknown): string {
  if (!(error instanceof ApiError)) {
    return "Something went wrong. Reload the page and try again.";
  }
  switch (error.kind) {
    case "network":
      return error.message;
    case "rate_limited":
      return error.retryAfterSeconds !== null
        ? `Too many attempts. Try again in ${formatDuration(error.retryAfterSeconds)}.`
        : "Too many attempts. Wait a little and try again.";
    case "unavailable":
      if (error.code === "billing_unavailable") {
        return "Online billing isn't available on this server right now. Your plan is unchanged.";
      }
      return "Stockwright is temporarily unavailable. Try again in a moment.";
    case "server":
      return `Something went wrong on our side.${
        error.requestId ? ` If it keeps happening, quote reference ${error.requestId}.` : ""
      }`;
    case "validation":
      return Object.keys(error.fieldErrors()).length > 0
        ? "Some fields need attention."
        : error.message;
    default:
      return error.message;
  }
}
