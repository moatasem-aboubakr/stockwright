import { describe, expect, it } from "vitest";

import {
  ACCOUNT_SETTINGS_ROUTES,
  ORG_SETTINGS_ROUTES,
  PRODUCT_ROUTES,
  availableProductRoutes,
  orgHomePath,
} from "./routes";

const stub = () => Promise.resolve({ default: () => null });

describe("route registry", () => {
  it("includes only product features whose module exists", () => {
    const routes = availableProductRoutes({
      "../features/data/index.tsx": stub,
      "../features/orders/index.tsx": stub,
      "../features/settings/index.tsx": stub,
    });
    expect(routes.map((r) => r.feature)).toEqual(["data", "orders"]);
    expect(orgHomePath(routes)).toBe("data");
  });

  it("falls back to organisation settings when no product feature is built", () => {
    expect(availableProductRoutes({})).toEqual([]);
    expect(orgHomePath([])).toBe("settings/organisation");
  });

  it("covers every product area of ARCHITECTURE §9 with unique paths", () => {
    expect(PRODUCT_ROUTES.map((r) => r.feature).sort()).toEqual([
      "data",
      "evidence",
      "forecasts",
      "models",
      "onboarding",
      "orders",
    ]);
    const paths = [...PRODUCT_ROUTES.map((r) => r.path), "settings"];
    expect(new Set(paths).size).toBe(paths.length);
  });

  it("gates sensitive settings by role", () => {
    const minRole = Object.fromEntries(ORG_SETTINGS_ROUTES.map((r) => [r.path, r.minRole]));
    expect(minRole).toMatchObject({
      organisation: "viewer",
      members: "viewer",
      invitations: "admin",
      "api-keys": "admin",
      billing: "admin",
      audit: "admin",
      export: "owner",
      delete: "owner",
    });
    expect(ACCOUNT_SETTINGS_ROUTES.map((r) => r.path)).toEqual(["security", "account"]);
  });

  it("loads every settings screen module", async () => {
    for (const route of [...ORG_SETTINGS_ROUTES, ...ACCOUNT_SETTINGS_ROUTES]) {
      const module = await route.load();
      expect(typeof module.default, route.path).toBe("function");
    }
  });
});
