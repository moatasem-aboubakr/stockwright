import { describe, expect, it } from "vitest";

import {
  clearFragmentToken,
  isSafeExternalRedirect,
  readFragmentToken,
  safeNextPath,
  signInPath,
} from "./navigation";

describe("safeNextPath", () => {
  it.each([
    ["/orgs/1/settings/members?x=1", "/orgs/1/settings/members?x=1"],
    ["/", "/"],
  ])("accepts %s", (value, expected) => {
    expect(safeNextPath(value)).toBe(expected);
  });

  it.each([
    null,
    "",
    "https://evil.example/",
    "//evil.example/path",
    "/\\evil.example",
    "javascript:alert(1)",
    "orgs/1",
    "/ok\u0000",
    "/\tevil",
  ])("rejects %j", (value) => {
    expect(safeNextPath(value, "/fallback")).toBe("/fallback");
  });
});

describe("signInPath", () => {
  it("carries the destination unless it is the root", () => {
    expect(signInPath("/orgs/1?tab=a")).toBe("/sign-in?next=%2Forgs%2F1%3Ftab%3Da");
    expect(signInPath("/")).toBe("/sign-in");
    expect(signInPath("//evil")).toBe("/sign-in");
    expect(signInPath("/orgs", "/mfa")).toBe("/mfa?next=%2Forgs");
  });
});

describe("fragment tokens", () => {
  it("reads the token and removes only it from the address bar", () => {
    window.history.replaceState(null, "", "/verify-email?x=1#token=abc123&keep=1");
    expect(readFragmentToken()).toBe("abc123");
    clearFragmentToken();
    expect(window.location.hash).toBe("#keep=1");
    expect(window.location.search).toBe("?x=1");
    expect(readFragmentToken()).toBeNull();
  });

  it("returns null without a token", () => {
    expect(readFragmentToken("#token=")).toBeNull();
    expect(readFragmentToken("")).toBeNull();
  });
});

describe("isSafeExternalRedirect", () => {
  it("allows https and same-origin only", () => {
    expect(isSafeExternalRedirect("https://checkout.stripe.com/c/pay/x")).toBe(true);
    expect(isSafeExternalRedirect("http://localhost:3000/orgs", "http://localhost:3000")).toBe(
      true,
    );
    expect(isSafeExternalRedirect("http://evil.example/")).toBe(false);
    expect(isSafeExternalRedirect("javascript:alert(1)")).toBe(false);
    expect(isSafeExternalRedirect("not a url")).toBe(false);
  });
});
