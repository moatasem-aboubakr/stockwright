/**
 * The typed API client. Every request goes through `apiFetch`, which
 *   - sends cookies (same origin) and asks for JSON,
 *   - adds X-CSRF-Token to unsafe methods,
 *   - retries an unsafe request once with a fresh token after `403 csrf_failed` (the session's token
 *     rotates on sign-in, MFA completion and password change, possibly in another tab),
 *   - turns transport failures into `ApiError` (kind "network").
 *
 * Call endpoints with `api.GET("/api/v1/...")` etc. and pass the result to `unwrap` (or `unwrapVoid` for
 * 204 responses) to get the data or a thrown `ApiError`.
 */

import createClient from "openapi-fetch";

import { getCsrfToken, setCsrfToken } from "./csrf";
import { apiErrorFrom, networkError } from "./errors";
import type { paths } from "./schema";

export const API_PREFIX = "/api/v1";
export const CSRF_HEADER = "X-CSRF-Token";
const UNSAFE_METHODS = new Set(["POST", "PUT", "PATCH", "DELETE"]);

type Fetch = (request: Request) => Promise<Response>;

function origin(): string {
  return window.location.origin;
}

async function isCsrfFailure(response: Response): Promise<boolean> {
  if (response.status !== 403) return false;
  try {
    const body: unknown = await response.clone().json();
    return (
      typeof body === "object" &&
      body !== null &&
      (body as { error?: { code?: unknown } }).error?.code === "csrf_failed"
    );
  } catch {
    return false;
  }
}

/** Fetch /auth/me and store its CSRF token. Returns the token, or null when there is no full session. */
export async function refreshCsrfToken(baseFetch: Fetch = (r) => fetch(r)): Promise<string | null> {
  let response: Response;
  try {
    response = await baseFetch(
      new Request(`${origin()}${API_PREFIX}/auth/me`, {
        credentials: "same-origin",
        headers: { Accept: "application/json" },
      }),
    );
  } catch {
    return null;
  }
  if (!response.ok) return null;
  const body = (await response.json()) as { csrf_token?: unknown };
  if (typeof body.csrf_token !== "string") return null;
  setCsrfToken(body.csrf_token);
  return body.csrf_token;
}

export function createApiFetch(baseFetch: Fetch = (r) => fetch(r)): Fetch {
  return async (request: Request): Promise<Response> => {
    const unsafe = UNSAFE_METHODS.has(request.method.toUpperCase());
    const retry = unsafe ? request.clone() : null;
    if (unsafe) {
      const token = getCsrfToken();
      if (token) request.headers.set(CSRF_HEADER, token);
    }
    let response: Response;
    try {
      response = await baseFetch(request);
    } catch (cause) {
      throw networkError(cause);
    }
    if (retry && (await isCsrfFailure(response))) {
      const fresh = await refreshCsrfToken(baseFetch);
      if (fresh) {
        retry.headers.set(CSRF_HEADER, fresh);
        try {
          response = await baseFetch(retry);
        } catch (cause) {
          throw networkError(cause);
        }
      }
    }
    return response;
  };
}

export function createApiClient(baseFetch?: Fetch) {
  return createClient<paths>({
    baseUrl: origin(),
    fetch: createApiFetch(baseFetch),
    credentials: "same-origin",
    headers: { Accept: "application/json" },
  });
}

export type ApiClient = ReturnType<typeof createApiClient>;

/** The shared client. Tests replace `globalThis.fetch`, which `apiFetch` calls at request time. */
export const api: ApiClient = createApiClient();

interface FetchResult<D> {
  data?: D;
  error?: unknown;
  response: Response;
}

/** The response data, or a thrown `ApiError` for any non-2xx status. */
export async function unwrap<D>(pending: Promise<FetchResult<D>>): Promise<D> {
  const { data, error, response } = await pending;
  if (!response.ok) throw apiErrorFrom(response, error);
  return data as D;
}

/** For endpoints that answer 204 No Content (or whose body the caller does not need). */
export async function unwrapVoid(pending: Promise<FetchResult<unknown>>): Promise<void> {
  const { error, response } = await pending;
  if (!response.ok) throw apiErrorFrom(response, error);
}

/** Absolute URL of an API path, for plain links such as file downloads (GET, cookie-authenticated). */
export function apiUrl(path: string): string {
  return `${API_PREFIX}${path.startsWith("/") ? path : `/${path}`}`;
}
