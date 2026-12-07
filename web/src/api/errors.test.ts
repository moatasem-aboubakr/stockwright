import { describe, expect, it } from "vitest";

import { ApiError, apiErrorFrom, isApiError, userMessage } from "./errors";

function error(
  status: number,
  code: string,
  extra: Partial<ConstructorParameters<typeof ApiError>[0]> = {},
) {
  return new ApiError({ status, code, message: `server says ${code}`, ...extra });
}

describe("ApiError.kind", () => {
  it.each([
    [0, "network_error", "network"],
    [401, "not_authenticated", "unauthenticated"],
    [401, "mfa_required", "mfa_required"],
    [401, "invalid_credentials", "credentials"],
    [403, "forbidden", "forbidden"],
    [403, "plan_limit_exceeded", "plan_limit"],
    [404, "org_not_found", "not_found"],
    [409, "last_owner", "conflict"],
    [410, "export_expired", "gone"],
    [422, "validation_error", "validation"],
    [400, "weak_password", "validation"],
    [429, "rate_limited", "rate_limited"],
    [503, "billing_unavailable", "unavailable"],
    [500, "internal_server_error", "server"],
    [418, "teapot", "client"],
  ] as const)("%i %s is %s", (status, code, kind) => {
    expect(error(status, code).kind).toBe(kind);
  });
});

describe("fieldErrors", () => {
  it("keys 422 messages by top-level body field", () => {
    const e = error(422, "validation_error", {
      details: {
        errors: [
          {
            loc: ["body", "email"],
            msg: "value is not a valid email address",
            type: "value_error",
          },
          { loc: ["body", "email"], msg: "second message ignored", type: "x" },
          { loc: ["body", "scopes", 0], msg: "Input should be 'read'", type: "enum" },
          { loc: "malformed", msg: 3 },
        ],
      },
    });
    expect(e.fieldErrors()).toEqual({
      email: "Value is not a valid email address.",
      scopes: "Input should be 'read'.",
    });
  });

  it("is empty for other errors", () => {
    expect(error(400, "weak_password").fieldErrors()).toEqual({});
  });
});

describe("userMessage", () => {
  it("explains waits for rate limits", () => {
    expect(userMessage(error(429, "rate_limited", { retryAfterSeconds: 30 }))).toMatch(
      /30 seconds/,
    );
    expect(userMessage(error(429, "rate_limited"))).toMatch(/Wait a little/);
  });

  it("distinguishes billing from general outages", () => {
    expect(userMessage(error(503, "billing_unavailable"))).toMatch(/billing isn't available/i);
    expect(userMessage(error(503, "database_unavailable"))).toMatch(/temporarily unavailable/i);
  });

  it("never shows internal details for server errors but gives a reference", () => {
    const message = userMessage(error(500, "internal_server_error", { requestId: "req-9" }));
    expect(message).not.toMatch(/server says/);
    expect(message).toMatch(/req-9/);
  });

  it("uses the server's message for domain errors", () => {
    expect(userMessage(error(409, "last_owner"))).toBe("server says last_owner");
  });

  it("is generic for non-API errors", () => {
    expect(userMessage(new Error("TypeError: x is undefined"))).not.toMatch(/TypeError/);
  });
});

describe("apiErrorFrom", () => {
  it("falls back to the status when the body is not an envelope", () => {
    const e = apiErrorFrom(new Response(null, { status: 404, statusText: "Not Found" }), "<html>");
    expect(e.code).toBe("http_404");
    expect(e.message).toBe("Not Found");
    expect(isApiError(e)).toBe(true);
    expect(isApiError(e, "other")).toBe(false);
  });

  it("reads an HTTP-date Retry-After", () => {
    const later = new Date(Date.now() + 120_000).toUTCString();
    const e = apiErrorFrom(
      new Response(null, { status: 429, headers: { "Retry-After": later } }),
      null,
    );
    expect(e.retryAfterSeconds).toBeGreaterThan(100);
  });
});
