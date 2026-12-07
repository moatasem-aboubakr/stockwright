import { describe, expect, it, vi } from "vitest";

import { apiError, json, mockApi } from "../test/mockApi";
import { api, createApiFetch, unwrap, unwrapVoid } from "./client";
import { getCsrfToken, setCsrfToken, setPendingMfaCsrfToken } from "./csrf";
import { ApiError } from "./errors";

const ORG = "11111111-1111-4111-8111-111111111111";

describe("apiFetch", () => {
  it("sends the CSRF token on unsafe methods only", async () => {
    const server = mockApi({
      "GET /api/v1/orgs": () => json(200, []),
      "POST /api/v1/orgs": () => json(201, { id: ORG }),
    });
    setCsrfToken("token-1");
    await unwrap(api.GET("/api/v1/orgs"));
    await unwrap(api.POST("/api/v1/orgs", { body: { name: "Acme" } }));
    const [get, post] = server.requests;
    expect(get?.headers.get("X-CSRF-Token")).toBeNull();
    expect(post?.headers.get("X-CSRF-Token")).toBe("token-1");
    expect(post?.body).toEqual({ name: "Acme" });
  });

  it("retries an unsafe request once with a fresh token after csrf_failed", async () => {
    let attempts = 0;
    const server = mockApi({
      "DELETE /api/v1/orgs/:org/api-keys/:key": (request) => {
        attempts += 1;
        return request.headers.get("X-CSRF-Token") === "fresh"
          ? json(204, null)
          : apiError(403, "csrf_failed", "Missing or invalid CSRF token.");
      },
      "GET /api/v1/auth/me": () => json(200, { csrf_token: "fresh", user: {}, orgs: [] }),
    });
    setCsrfToken("stale");
    await unwrapVoid(
      api.DELETE("/api/v1/orgs/{org_id}/api-keys/{key_id}", {
        params: { path: { org_id: ORG, key_id: "k1" } },
      }),
    );
    expect(attempts).toBe(2);
    expect(getCsrfToken()).toBe("fresh");
    expect(server.calls("GET /api/v1/auth/me")).toHaveLength(1);
  });

  it("does not retry when the session is gone", async () => {
    mockApi({
      "POST /api/v1/orgs": () => apiError(403, "csrf_failed"),
      "GET /api/v1/auth/me": () => apiError(401, "not_authenticated"),
    });
    setCsrfToken("stale");
    await expect(unwrap(api.POST("/api/v1/orgs", { body: { name: "x" } }))).rejects.toMatchObject({
      status: 403,
      code: "csrf_failed",
    });
  });

  it("does not retry other 403s", async () => {
    const server = mockApi({ "POST /api/v1/orgs": () => apiError(403, "forbidden") });
    await expect(unwrap(api.POST("/api/v1/orgs", { body: { name: "x" } }))).rejects.toMatchObject({
      kind: "forbidden",
    });
    expect(server.requests).toHaveLength(1);
  });

  it("turns transport failures into network errors", async () => {
    vi.stubGlobal("fetch", vi.fn().mockRejectedValue(new TypeError("Failed to fetch")));
    const error = await unwrap(api.GET("/api/v1/orgs")).catch((e: unknown) => e);
    expect(error).toBeInstanceOf(ApiError);
    expect((error as ApiError).kind).toBe("network");
  });

  it("uses the pending-MFA token until a full session token replaces it", async () => {
    setPendingMfaCsrfToken("pending");
    expect(window.sessionStorage.getItem("sw.csrf.pending")).toBe("pending");
    const seen: (string | null)[] = [];
    const fetchFn = createApiFetch(async (request) => {
      seen.push(request.headers.get("X-CSRF-Token"));
      return json(200, {});
    });
    await fetchFn(new Request("http://localhost:3000/api/v1/auth/login/mfa", { method: "POST" }));
    setCsrfToken("full");
    await fetchFn(new Request("http://localhost:3000/api/v1/orgs", { method: "POST" }));
    expect(seen).toEqual(["pending", "full"]);
    expect(window.sessionStorage.getItem("sw.csrf.pending")).toBeNull();
  });
});

describe("unwrap", () => {
  it("maps the error envelope, request id and Retry-After", async () => {
    mockApi({
      "POST /api/v1/auth/login": () =>
        apiError(
          429,
          "rate_limited",
          "Too many requests; try again later.",
          { retry_after_seconds: 42 },
          {
            "X-Request-ID": "req-123",
            "Retry-After": "42",
          },
        ),
    });
    const error = (await unwrap(
      api.POST("/api/v1/auth/login", { body: { email: "a@b.test", password: "x" } }),
    ).catch((e: unknown) => e)) as ApiError;
    expect(error.kind).toBe("rate_limited");
    expect(error.code).toBe("rate_limited");
    expect(error.requestId).toBe("req-123");
    expect(error.retryAfterSeconds).toBe(42);
  });

  it("copes with a non-JSON error body", async () => {
    vi.stubGlobal(
      "fetch",
      vi
        .fn()
        .mockResolvedValue(new Response("Bad gateway", { status: 502, statusText: "Bad Gateway" })),
    );
    const error = (await unwrap(api.GET("/api/v1/orgs")).catch((e: unknown) => e)) as ApiError;
    expect(error.kind).toBe("server");
    expect(error.code).toBe("http_502");
  });
});
