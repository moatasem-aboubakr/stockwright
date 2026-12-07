/**
 * A small in-memory API for tests: route handlers keyed by "METHOD /path" (path may contain :params),
 * installed as the global fetch. Every request is recorded for assertions.
 */
import { vi } from "vitest";

export interface RecordedRequest {
  method: string;
  path: string;
  search: string;
  headers: Headers;
  body: unknown;
}

export type Handler = (
  request: RecordedRequest,
  params: Record<string, string>,
) => Response | Promise<Response>;

export function json(
  status: number,
  body: unknown,
  headers: Record<string, string> = {},
): Response {
  if (status === 204) return new Response(null, { status, headers });
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json", ...headers },
  });
}

export function apiError(
  status: number,
  code: string,
  message = code,
  details?: Record<string, unknown>,
  headers: Record<string, string> = {},
): Response {
  return json(status, { error: { code, message, ...(details ? { details } : {}) } }, headers);
}

function match(pattern: string, path: string): Record<string, string> | null {
  const a = pattern.split("/");
  const b = path.split("/");
  if (a.length !== b.length) return null;
  const params: Record<string, string> = {};
  for (let i = 0; i < a.length; i += 1) {
    const p = a[i] ?? "";
    const v = b[i] ?? "";
    if (p.startsWith(":")) params[p.slice(1)] = decodeURIComponent(v);
    else if (p !== v) return null;
  }
  return params;
}

export interface MockApi {
  requests: RecordedRequest[];
  on: (route: string, handler: Handler) => void;
  calls: (route: string) => RecordedRequest[];
}

export function mockApi(routes: Record<string, Handler> = {}): MockApi {
  const table = new Map(Object.entries(routes));
  const requests: RecordedRequest[] = [];
  const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
    const request = input instanceof Request ? input : new Request(input, init);
    const url = new URL(request.url);
    const text = request.method === "GET" || request.method === "HEAD" ? "" : await request.text();
    let body: unknown = undefined;
    if (text) {
      try {
        body = JSON.parse(text);
      } catch {
        body = text;
      }
    }
    const recorded: RecordedRequest = {
      method: request.method,
      path: url.pathname,
      search: url.search,
      headers: request.headers,
      body,
    };
    requests.push(recorded);
    for (const [route, handler] of table) {
      const [method, pattern = ""] = route.split(" ");
      if (method !== request.method) continue;
      const params = match(pattern, url.pathname);
      if (params) return handler(recorded, params);
    }
    return apiError(404, "not_found", `No mock for ${request.method} ${url.pathname}`);
  });
  vi.stubGlobal("fetch", fetchMock);
  return {
    requests,
    on: (route, handler) => table.set(route, handler),
    calls: (route) => {
      const [method, pattern = ""] = route.split(" ");
      return requests.filter((r) => r.method === method && match(pattern, r.path) !== null);
    },
  };
}
