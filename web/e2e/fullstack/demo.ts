/**
 * Identifiers of the seeded demo organisation's records, read from the real API with the signed-in page's
 * session (the specs never hard-code ids: every run seeds a new database).
 */
import { expect, type Page } from "@playwright/test";

import { DEMO } from "./support";

export interface DemoIds {
  orgId: string;
  ordersUploadId: string;
  runId: string;
  proposalId: string;
  /** A SKU with steady demand, so its charts have something to show. */
  sku: string;
}

interface Paged<T> {
  items: T[];
}

async function getJson<T>(page: Page, path: string): Promise<T> {
  const response = await page.request.get(`/api/v1${path}`);
  expect(response.status(), path).toBe(200);
  return (await response.json()) as T;
}

export async function demoIds(page: Page): Promise<DemoIds> {
  const orgs = await getJson<{ id: string; name: string }[]>(page, "/orgs");
  const orgId = DEMO.orgId ?? orgs[0]?.id;
  if (!orgId) throw new Error("the demo user has no organisation");
  const org = `/orgs/${orgId}`;
  const uploads = await getJson<Paged<{ id: string; filename: string }>>(
    page,
    `${org}/uploads?limit=50`,
  );
  const orders = uploads.items.find((u) => u.filename === "demo-orders.csv");
  const latest = await getJson<{
    run: { id: string };
    items: { sku: string; recent_weekly_mean: number | null }[];
  }>(page, `${org}/forecasts/latest?limit=200`);
  const proposals = await getJson<Paged<{ id: string; created_at: string }>>(
    page,
    `${org}/order-proposals?limit=50`,
  );
  // The oldest proposal is the seeded one; later ones belong to tests that run before.
  const proposal = [...proposals.items].sort((a, b) => a.created_at.localeCompare(b.created_at))[0];
  const busiest = [...latest.items].sort(
    (a, b) => (b.recent_weekly_mean ?? 0) - (a.recent_weekly_mean ?? 0),
  )[0];
  if (!orders || !proposal || !busiest)
    throw new Error("the demo organisation is not fully seeded");
  return {
    orgId,
    ordersUploadId: orders.id,
    runId: latest.run.id,
    proposalId: proposal.id,
    sku: busiest.sku,
  };
}
