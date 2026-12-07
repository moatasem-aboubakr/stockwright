import { describe, expect, it, vi } from "vitest";

import { onAuthEvent, reportAuthError } from "./authEvents";
import { ApiError } from "./errors";
import { createQueryClient, shouldRetry } from "./queryClient";

const e = (status: number, code: string) => new ApiError({ status, code, message: code });

describe("shouldRetry", () => {
  it("retries transport failures, outages and 5xx a limited number of times", () => {
    expect(shouldRetry(0, e(0, "network_error"))).toBe(true);
    expect(shouldRetry(1, e(503, "database_unavailable"))).toBe(true);
    expect(shouldRetry(0, e(500, "internal_server_error"))).toBe(true);
    expect(shouldRetry(2, e(500, "internal_server_error"))).toBe(false);
  });

  it("never retries client errors or billing being unconfigured", () => {
    expect(shouldRetry(0, e(401, "not_authenticated"))).toBe(false);
    expect(shouldRetry(0, e(403, "forbidden"))).toBe(false);
    expect(shouldRetry(0, e(422, "validation_error"))).toBe(false);
    expect(shouldRetry(0, e(503, "billing_unavailable"))).toBe(false);
    expect(shouldRetry(0, new Error("boom"))).toBe(false);
  });
});

describe("auth error routing", () => {
  it("announces an expired session or a pending MFA step from any query or mutation", async () => {
    const client = createQueryClient();
    client.setDefaultOptions({ queries: { retry: false } });
    const listener = vi.fn();
    const stop = onAuthEvent(listener);
    await client
      .query({ queryKey: ["a"], queryFn: () => Promise.reject(e(401, "not_authenticated")) })
      .catch(() => undefined);
    await client
      .getMutationCache()
      .build(client, { mutationFn: () => Promise.reject(e(401, "mfa_required")) })
      .execute(undefined)
      .catch(() => undefined);
    await client
      .query({ queryKey: ["b"], queryFn: () => Promise.reject(e(401, "invalid_credentials")) })
      .catch(() => undefined);
    stop();
    expect(listener.mock.calls).toEqual([["unauthenticated"], ["mfa_required"]]);
  });
});

describe("reportAuthError", () => {
  it("announces each auth failure once, however many layers see it", () => {
    const listener = vi.fn();
    const stop = onAuthEvent(listener);
    const expired = e(401, "not_authenticated");
    expect(reportAuthError(expired)).toBe(true);
    expect(reportAuthError(expired)).toBe(true);
    expect(reportAuthError(e(401, "mfa_required"))).toBe(true);
    expect(reportAuthError(e(401, "invalid_credentials"))).toBe(false);
    expect(reportAuthError(e(403, "forbidden"))).toBe(false);
    expect(reportAuthError(new Error("boom"))).toBe(false);
    stop();
    expect(listener.mock.calls).toEqual([["unauthenticated"], ["mfa_required"]]);
  });
});
