import { fireEvent, screen, waitFor, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { beforeEach, describe, expect, it, vi } from "vitest";

import { ORG_A, ORG_B, makeMe, membership } from "../../test/fixtures";
import { apiError, json, mockApi, type Handler } from "../../test/mockApi";
import { renderApp } from "../../test/render";
import {
  FakeXhr,
  MEMBERS,
  UPLOAD_ID,
  catalogItem,
  catalogSku,
  page,
  signedIn,
  supply,
  upload,
} from "../product/testing";
import { productPath } from "../../app/routes";
import { skuFromPathname } from "../product/common";
import { productChanges } from "./SkuPage";
import { ruleSentence, supplyBody } from "./SupplyPage";
import { reasonRows } from "./UploadReport";
import { acceptedFileName } from "./upload";

beforeEach(() => {
  vi.stubGlobal("XMLHttpRequest", FakeXhr);
});

function csv(name: string, text = "sku,as_of,on_hand\r\nMUG-BLUE,2026-12-06,14\r\n") {
  return new File([text], name, { type: "text/csv" });
}

const listRoutes: Record<string, Handler> = {
  "GET /api/v1/orgs/:org/uploads": () => json(200, page([])),
};

describe("upload helpers", () => {
  it("accepts .csv and .csv.gz names only", () => {
    expect(acceptedFileName("Orders.CSV")).toBe(true);
    expect(acceptedFileName("orders.csv.gz")).toBe(true);
    expect(acceptedFileName("orders.xlsx")).toBe(false);
    expect(acceptedFileName("orders.gz")).toBe(false);
  });

  it("lists held-back and flagged reasons, most frequent first", () => {
    expect(reasonRows(upload().report)).toEqual([
      { code: "duplicate_line", count: 5, kept: false },
      { code: "bad_date", count: 3, kept: false },
      { code: "quantity_outlier", count: 2, kept: true },
    ]);
    expect(reasonRows(null)).toEqual([]);
  });
});

describe("uploading a file", () => {
  it("sends the file with progress, then shows the server's validation report", async () => {
    let release: () => void = () => undefined;
    const held = new Promise<void>((resolve) => {
      release = resolve;
    });
    const server = signedIn("analyst", {
      ...listRoutes,
      "POST /api/v1/orgs/:org/uploads": async () => {
        await held;
        return json(
          201,
          upload({ kind: "inventory", filename: "stock.csv", status: "processing", report: null }),
        );
      },
      "GET /api/v1/orgs/:org/uploads/:id": () =>
        json(200, upload({ kind: "inventory", filename: "stock.csv", status: "accepted" })),
    });
    renderApp(`/orgs/${ORG_A}/data?kind=inventory`);
    const form = await screen.findByRole("form", { name: "Upload a file" });
    expect(within(form).getByLabelText("What's in the file")).toHaveValue("inventory");
    await userEvent.upload(within(form).getByLabelText("File"), csv("stock.csv"));
    await userEvent.click(within(form).getByRole("button", { name: "Upload" }));

    const progress = await screen.findByRole("progressbar", { name: "Uploading stock.csv" });
    expect(progress).toHaveAttribute("aria-valuetext", "49% of 43 bytes");
    release();

    expect(await screen.findByRole("table", { name: "Rows by reason" })).toBeInTheDocument();
    expect(screen.getByText("Duplicate line")).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Open the full report" })).toHaveAttribute(
      "href",
      `/orgs/${ORG_A}/data/uploads/${UPLOAD_ID}`,
    );

    const post = server.calls("POST /api/v1/orgs/:org/uploads")[0]!;
    expect(post.headers.get("X-CSRF-Token")).toBe("csrf-from-me");
    expect(String(post.body)).toContain('name="kind"');
    const sent = FakeXhr.last?.body;
    expect(sent?.get("kind")).toBe("inventory");
    expect((sent?.get("file") as File).name).toBe("stock.csv");
  });

  it("checks the file before sending it", async () => {
    const server = signedIn("analyst", listRoutes);
    renderApp(`/orgs/${ORG_A}/data`);
    const form = await screen.findByRole("form", { name: "Upload a file" });
    await userEvent.click(within(form).getByRole("button", { name: "Upload" }));
    expect(await within(form).findByText("Choose a CSV file to upload.")).toBeInTheDocument();
    expect(within(form).getByLabelText("File")).toHaveAttribute("aria-invalid", "true");

    // The accept attribute filters the picker; a dropped file of another type is still caught.
    fireEvent.change(within(form).getByLabelText("File"), {
      target: { files: [new File(["x"], "orders.xlsx")] },
    });
    await userEvent.click(within(form).getByRole("button", { name: "Upload" }));
    expect(
      await within(form).findByText("Upload a .csv file or a gzip-compressed .csv.gz file."),
    ).toBeInTheDocument();
    expect(server.calls("POST /api/v1/orgs/:org/uploads")).toHaveLength(0);
  });

  it("shows request errors from the server", async () => {
    signedIn("analyst", {
      ...listRoutes,
      "POST /api/v1/orgs/:org/uploads": () =>
        apiError(400, "bad_encoding", "The file is not valid UTF-8 (byte 0xff at offset 12)."),
    });
    renderApp(`/orgs/${ORG_A}/data`);
    const form = await screen.findByRole("form", { name: "Upload a file" });
    await userEvent.upload(within(form).getByLabelText("File"), csv("orders.csv"));
    await userEvent.click(within(form).getByRole("button", { name: "Upload" }));
    expect(
      await within(form).findByText("The file is not valid UTF-8 (byte 0xff at offset 12)."),
    ).toBeInTheDocument();
    expect(within(form).getByText("The upload didn't go through")).toBeInTheDocument();
  });

  it("says when the same file was uploaded before", async () => {
    signedIn("analyst", {
      ...listRoutes,
      "POST /api/v1/orgs/:org/uploads": () => json(200, upload()),
      "GET /api/v1/orgs/:org/uploads/:id": () => json(200, upload()),
    });
    renderApp(`/orgs/${ORG_A}/data`);
    const form = await screen.findByRole("form", { name: "Upload a file" });
    await userEvent.upload(within(form).getByLabelText("File"), csv("orders-2026.csv"));
    await userEvent.click(within(form).getByRole("button", { name: "Upload" }));
    expect(await screen.findByText("Already uploaded")).toBeInTheDocument();
  });

  it("retries once with a fresh CSRF token", async () => {
    let attempts = 0;
    const server = signedIn("analyst", {
      ...listRoutes,
      "POST /api/v1/orgs/:org/uploads": () => {
        attempts += 1;
        return attempts === 1
          ? apiError(403, "csrf_failed", "CSRF check failed.")
          : json(201, upload({ status: "accepted" }));
      },
      "GET /api/v1/orgs/:org/uploads/:id": () => json(200, upload()),
    });
    let meCalls = 0;
    server.on("GET /api/v1/auth/me", () => {
      meCalls += 1;
      const me = makeMe([membership(ORG_A, "analyst")]);
      return json(200, meCalls === 1 ? me : { ...me, csrf_token: "rotated" });
    });
    renderApp(`/orgs/${ORG_A}/data`);
    const form = await screen.findByRole("form", { name: "Upload a file" });
    await userEvent.upload(within(form).getByLabelText("File"), csv("orders.csv"));
    await userEvent.click(within(form).getByRole("button", { name: "Upload" }));
    expect(await screen.findByText("File uploaded")).toBeInTheDocument();
    const posts = server.calls("POST /api/v1/orgs/:org/uploads");
    expect(posts).toHaveLength(2);
    expect(posts[1]!.headers.get("X-CSRF-Token")).toBe("rotated");
  });

  // The upload is sent to the organisation it was started in; if the member switches organisation while it
  // is in flight, its result must not appear (or be cached) under the new one.
  it("keeps an upload that finishes after an org switch out of the new organisation", async () => {
    let release: () => void = () => undefined;
    const held = new Promise<void>((resolve) => {
      release = resolve;
    });
    let answered = false;
    const server = mockApi({
      "GET /api/v1/auth/me": () =>
        json(200, makeMe([membership(ORG_A, "owner"), membership(ORG_B, "owner")])),
      "GET /api/v1/orgs/:org/members": () => json(200, MEMBERS),
      ...listRoutes,
      "POST /api/v1/orgs/:org/uploads": async () => {
        await held;
        answered = true;
        return json(201, upload({ filename: "acme-only-orders.csv", status: "accepted" }));
      },
      "GET /api/v1/orgs/:org/uploads/:id": (_request, p) =>
        p.org === ORG_A
          ? json(200, upload({ filename: "acme-only-orders.csv", status: "accepted" }))
          : apiError(404, "not_found", "Upload not found."),
    });
    renderApp(`/orgs/${ORG_A}/data`);
    const form = await screen.findByRole("form", { name: "Upload a file" });
    await userEvent.upload(within(form).getByLabelText("File"), csv("acme-only-orders.csv"));
    await userEvent.click(within(form).getByRole("button", { name: "Upload" }));
    await screen.findByRole("progressbar");

    await userEvent.click(screen.getByRole("button", { name: /Organisation: Acme Hardware/ }));
    await userEvent.click(screen.getByRole("link", { name: /Birch Books/ }));
    await screen.findByRole("button", { name: /Organisation: Birch Books/ });
    release();
    await waitFor(() => expect(answered).toBe(true));
    await new Promise((resolve) => setTimeout(resolve, 50));

    expect(server.calls("POST /api/v1/orgs/:org/uploads")[0]!.path).toContain(ORG_A);
    expect(screen.getByRole("button", { name: /Organisation: Birch Books/ })).toBeInTheDocument();
    expect(screen.queryByText(/acme-only-orders\.csv/)).not.toBeInTheDocument();
    expect(screen.queryByText("File uploaded")).not.toBeInTheDocument();
    expect(screen.queryByRole("link", { name: "Open the full report" })).not.toBeInTheDocument();
    expect(
      server.calls("GET /api/v1/orgs/:org/uploads/:id").filter((c) => c.path.includes(ORG_B)),
    ).toHaveLength(0);
  });

  it("explains the role needed to upload", async () => {
    signedIn("viewer", listRoutes);
    renderApp(`/orgs/${ORG_A}/data`);
    expect(await screen.findByText("Analysts and above can upload data.")).toBeInTheDocument();
    expect(screen.queryByRole("form", { name: "Upload a file" })).not.toBeInTheDocument();
  });
});

describe("upload report", () => {
  it("explains a rejected file", async () => {
    signedIn("viewer", {
      "GET /api/v1/orgs/:org/uploads/:id": () =>
        json(
          200,
          upload({
            status: "rejected",
            rows_accepted: 0,
            rows_quarantined: 0,
            report: {
              rejected: true,
              rows_total: null,
              errors: [
                {
                  code: "missing_columns",
                  message: "required columns are missing: unit_price (did you mean 'price'?)",
                  details: { columns: ["unit_price"] },
                },
              ],
              warnings: [],
              quarantine_reasons: {},
              flagged_reasons: {},
            },
          }),
        ),
    });
    renderApp(`/orgs/${ORG_A}/data/uploads/${UPLOAD_ID}`);
    expect(
      await screen.findByRole("heading", { level: 1, name: "orders-2026.csv" }),
    ).toBeInTheDocument();
    const alert = screen
      .getByText("The file was rejected; nothing from it was stored")
      .closest(".sw-alert")!;
    expect(alert).toHaveTextContent("Required columns are missing.");
    expect(alert).toHaveTextContent(
      "Required columns are missing: unit_price (did you mean 'price'?).",
    );
    expect(
      within(alert as HTMLElement).getByText("unit_price", { selector: "code" }),
    ).toBeInTheDocument();
  });

  it("filters and pages the held-back rows by reason", async () => {
    const server = signedIn("viewer", {
      "GET /api/v1/orgs/:org/uploads/:id": () => json(200, upload()),
      "GET /api/v1/orgs/:org/uploads/:id/quarantine": (request) => {
        const reason = new URLSearchParams(request.search).get("reason");
        return json(
          200,
          page(
            [
              {
                row_number: 17,
                reason_code: reason ?? "bad_date",
                raw: { order_id: "A-17", sku: "MUG-BLUE", ordered_at: "", customer_ref: "3f2a9c" },
              },
            ],
            reason ? 5 : 8,
          ),
        );
      },
    });
    renderApp(`/orgs/${ORG_A}/data/uploads/${UPLOAD_ID}`);
    const table = await screen.findByRole("table", { name: "Rows held back" });
    expect(within(table).getByRole("rowheader", { name: "17" })).toBeInTheDocument();
    expect(within(table).getByText("(blank)")).toBeInTheDocument();
    expect(within(table).getByText("3f2a9c")).toBeInTheDocument();

    await userEvent.click(
      screen.getByRole("button", { name: "Show rows held back as Duplicate line" }),
    );
    expect(
      await screen.findByRole("table", { name: "Rows held back as Duplicate line" }),
    ).toBeInTheDocument();
    expect(screen.getByLabelText("Reason")).toHaveValue("duplicate_line");
    const calls = server.calls("GET /api/v1/orgs/:org/uploads/:id/quarantine");
    expect(calls.at(-1)?.search).toContain("reason=duplicate_line");
    expect(calls.at(-1)?.search).toContain("offset=0");
  });
});

describe("catalogue", () => {
  it("searches, filters, sorts and pages on the server", async () => {
    const server = signedIn("viewer", {
      "GET /api/v1/orgs/:org/catalog": () =>
        json(
          200,
          page(
            [
              catalogItem(),
              catalogItem({ sku: "TEA-TIN", cls: "lumpy", quality_flags: ["missing_unit_cost"] }),
            ],
            60,
            0,
            25,
          ),
        ),
      "GET /api/v1/orgs/:org/catalog/:sku": (_r, p) => json(200, catalogSku({ sku: p.sku! })),
    });
    renderApp(`/orgs/${ORG_A}/data/catalog`);
    expect(await screen.findByRole("link", { name: "MUG-BLUE" })).toHaveAttribute(
      "href",
      `/orgs/${ORG_A}/data/catalog/MUG-BLUE`,
    );
    const table = screen.getByRole("table", { name: "All SKUs" });
    expect(within(table).getByText("Lumpy")).toBeInTheDocument();
    expect(within(table).getByText("No unit cost")).toBeInTheDocument();
    await waitFor(() =>
      expect(
        screen.getAllByRole("img", { name: /Units per week over the last 6 weeks/ }),
      ).toHaveLength(2),
    );

    await userEvent.type(screen.getByLabelText("Search SKU or description"), "mug");
    await waitFor(() =>
      expect(server.calls("GET /api/v1/orgs/:org/catalog").at(-1)?.search).toContain("q=mug"),
    );
    await userEvent.selectOptions(screen.getByLabelText("Demand class"), "lumpy");
    await waitFor(() =>
      expect(server.calls("GET /api/v1/orgs/:org/catalog").at(-1)?.search).toContain("cls=lumpy"),
    );
    await userEvent.click(screen.getByRole("button", { name: /Units sold/ }));
    await waitFor(() =>
      expect(server.calls("GET /api/v1/orgs/:org/catalog").at(-1)?.search).toContain("sort=total"),
    );
    await userEvent.click(screen.getByRole("button", { name: "Next" }));
    await waitFor(() =>
      expect(server.calls("GET /api/v1/orgs/:org/catalog").at(-1)?.search).toContain("offset=25"),
    );
    expect(screen.getByText("26–50 of 60")).toBeInTheDocument();
  });
});

describe("SKU page", () => {
  it("shows the weekly history with closures and a data table", async () => {
    signedIn("viewer", {
      "GET /api/v1/orgs/:org/catalog/:sku": () => json(200, catalogSku()),
      "GET /api/v1/orgs/:org/settings/supply": () => json(200, supply()),
    });
    renderApp(`/orgs/${ORG_A}/data/catalog/MUG-BLUE`);
    const chart = await screen.findByRole("img", {
      name: /Weekly units sold Units sold per week for 6 weeks/,
    });
    expect(chart).toHaveAccessibleName(/1 weeks were closures/);
    expect(screen.getByText("Closed week (no sales at all)")).toBeInTheDocument();
    await userEvent.click(screen.getByText("Show the data as a table"));
    const table = screen.getByRole("table", { name: "Weekly units sold" });
    expect(within(table).getAllByRole("row")).toHaveLength(7);
    // Viewers see the settings without a form.
    expect(screen.getByText("Analysts and above can edit product settings.")).toBeInTheDocument();
    expect(screen.queryByRole("form", { name: "Product settings" })).not.toBeInTheDocument();
  });

  it("saves only the settings that changed and reports field errors", async () => {
    const server = signedIn("analyst", {
      "GET /api/v1/orgs/:org/catalog/:sku": () => json(200, catalogSku()),
      "GET /api/v1/orgs/:org/settings/supply": () => json(200, supply()),
      "PATCH /api/v1/orgs/:org/products/:sku": (request) => {
        const body = request.body as Record<string, unknown>;
        if (body.lead_time_cv !== undefined) {
          return apiError(422, "validation_error", "Invalid request.", {
            errors: [
              { loc: ["body", "lead_time_cv"], msg: "Input should be less than or equal to 3" },
            ],
          });
        }
        return json(200, { ...catalogItem(), ...body });
      },
    });
    renderApp(`/orgs/${ORG_A}/data/catalog/MUG-BLUE`);
    const form = await screen.findByRole("form", { name: "Product settings" });
    const moq = within(form).getByLabelText("Minimum order quantity");
    await userEvent.clear(moq);
    await userEvent.type(moq, "0");
    await userEvent.click(within(form).getByRole("button", { name: "Save product settings" }));
    expect(
      await within(form).findByText("Enter a whole number from 1 to 1000000."),
    ).toBeInTheDocument();
    expect(moq).toHaveFocus();
    expect(server.calls("PATCH /api/v1/orgs/:org/products/:sku")).toHaveLength(0);

    await userEvent.clear(moq);
    await userEvent.type(moq, "12");
    await userEvent.clear(within(form).getByLabelText(/Unit cost/));
    await userEvent.click(within(form).getByRole("button", { name: "Save product settings" }));
    expect(await screen.findByText("Product settings saved")).toBeInTheDocument();
    expect(server.calls("PATCH /api/v1/orgs/:org/products/:sku")[0]?.body).toEqual({
      moq: 12,
      unit_cost: null,
    });

    const cv = within(form).getByLabelText(/Lead-time variability/);
    await userEvent.clear(cv);
    await userEvent.type(cv, "2.5");
    await userEvent.click(within(form).getByRole("button", { name: "Save product settings" }));
    expect(
      await within(form).findByText("Input should be less than or equal to 3."),
    ).toBeInTheDocument();
  });

  // Reserved and unusual characters a merchant's SKUs really contain, plus a SKU that literally holds an
  // escape sequence ("A%2FB"), which must not be confused with the SKU "A/B".
  const AWKWARD_SKUS = [
    "BOX/12 PACK",
    "A%2FB",
    "A/B",
    "50% OFF",
    "100%25",
    "C#1",
    "WHAT?NOW",
    "  SPACED  OUT ",
    "CAFÉ-☕-ÜBER",
    "a+b&c=d;e",
  ];

  it.each(AWKWARD_SKUS)(
    "opens the product page of SKU %j and asks the API for exactly it",
    async (sku) => {
      const server = signedIn("viewer", {
        "GET /api/v1/orgs/:org/catalog/:sku": (_r, p) => json(200, catalogSku({ sku: p.sku! })),
        "GET /api/v1/orgs/:org/settings/supply": () => json(200, supply()),
      });
      const { router } = renderApp(productPath(ORG_A, "data", "catalog", sku));
      expect((await screen.findByRole("heading", { level: 1 })).textContent).toContain(sku);
      expect(router.state.location.pathname).toBe(
        `/orgs/${ORG_A}/data/catalog/${encodeURIComponent(sku)}`,
      );
      const call = server.calls("GET /api/v1/orgs/:org/catalog/:sku")[0];
      expect(call?.path).toBe(`/api/v1/orgs/${ORG_A}/catalog/${encodeURIComponent(sku)}`);
      expect(decodeURIComponent(call?.path.split("/").at(-1) ?? "")).toBe(sku);
    },
  );

  it("follows catalogue links to the right product, round trip through the router", async () => {
    // The list holds "A%2FB" but not "A/B": the product page must never ask for "A/B".
    const skus = ["A%2FB", "C#1 ?"];
    const server = signedIn("viewer", {
      "GET /api/v1/orgs/:org/catalog": () =>
        json(
          200,
          page(
            skus.map((sku) => catalogItem({ sku })),
            skus.length,
            0,
            25,
          ),
        ),
      "GET /api/v1/orgs/:org/catalog/:sku": (_r, p) => json(200, catalogSku({ sku: p.sku! })),
      "GET /api/v1/orgs/:org/settings/supply": () => json(200, supply()),
    });
    const { router } = renderApp(`/orgs/${ORG_A}/data/catalog`);
    await userEvent.click(await screen.findByRole("link", { name: "A%2FB" }));
    expect(await screen.findByRole("heading", { level: 1, name: "A%2FB" })).toBeInTheDocument();
    expect(router.state.location.pathname).toBe(`/orgs/${ORG_A}/data/catalog/A%252FB`);
    const fetched = server
      .calls("GET /api/v1/orgs/:org/catalog/:sku")
      .map((r) => decodeURIComponent(r.path.split("/").at(-1) ?? ""));
    expect(fetched).toContain("A%2FB");
    expect(fetched).not.toContain("A/B");
  });

  it("decodes the SKU segment once, and only once", () => {
    expect(skuFromPathname("/orgs/x/data/catalog/A%252FB")).toBe("A%2FB");
    expect(skuFromPathname("/orgs/x/data/catalog/A%2FB")).toBe("A/B");
    expect(skuFromPathname("/orgs/x/data/catalog/50%25%20OFF/")).toBe("50% OFF");
    expect(skuFromPathname("/orgs/x/data/catalog/C%231%3F")).toBe("C#1?");
    // A malformed escape typed by hand falls back to what the router matched.
    expect(skuFromPathname("/orgs/x/data/catalog/100%", "100%")).toBe("100%");
    for (const sku of AWKWARD_SKUS) {
      expect(skuFromPathname(productPath("org", "data", "catalog", sku))).toBe(sku);
      expect(skuFromPathname(productPath("org", "forecasts", "runs", "r", "skus", sku))).toBe(sku);
    }
  });

  it("handles SKUs that contain a slash", async () => {
    const server = signedIn("viewer", {
      "GET /api/v1/orgs/:org/catalog/:sku": (_r, p) => json(200, catalogSku({ sku: p.sku! })),
      "GET /api/v1/orgs/:org/settings/supply": () => json(200, supply()),
    });
    renderApp(`/orgs/${ORG_A}/data/catalog/${encodeURIComponent("BOX/12 PACK")}`);
    expect(
      await screen.findByRole("heading", { level: 1, name: "BOX/12 PACK" }),
    ).toBeInTheDocument();
    expect(server.calls("GET /api/v1/orgs/:org/catalog/:sku")[0]?.path).toBe(
      `/api/v1/orgs/${ORG_A}/catalog/BOX%2F12%20PACK`,
    );
  });

  it("computes a minimal patch", () => {
    const item = catalogItem();
    expect(
      productChanges(item, {
        description: "  Blue enamel mug ",
        unit_cost: 3.2,
        unit_price: 7.5,
        moq: 6,
        case_pack: 12,
        lead_time_mean_weeks: 2,
        lead_time_cv: 0.25,
        active: false,
      }),
    ).toEqual({ case_pack: 12, active: false });
  });
});

describe("supply settings", () => {
  it("lets admins confirm the N-weeks rule and converts percentages", async () => {
    const server = signedIn("admin", {
      "GET /api/v1/orgs/:org/settings/supply": () => json(200, supply()),
      "PUT /api/v1/orgs/:org/settings/supply": (request) =>
        json(200, { ...(request.body as object), updated_at: "2026-12-07T10:00:00Z" }),
    });
    renderApp(`/orgs/${ORG_A}/data/supply`);
    expect(await screen.findByText("These are the defaults")).toBeInTheDocument();
    const form = screen.getByRole("form", { name: "Supply settings" });
    expect(within(form).getByLabelText("Service target (%)")).toHaveAccessibleDescription(
      /^Chance of not running out over the lead time plus one review period, 50 to 99\.5\. This is not the fill rate/,
    );
    const cover = within(form).getByLabelText("Cover (N weeks)");
    await userEvent.clear(cover);
    await userEvent.type(cover, "6");
    expect(within(form).getByText(ruleSentence(6, 8))).toBeInTheDocument();
    await userEvent.type(within(form).getByLabelText(/Budget per order/), "2500");
    await userEvent.click(within(form).getByRole("button", { name: "Save supply settings" }));
    expect(await screen.findByText("Supply settings saved")).toBeInTheDocument();
    expect(server.calls("PUT /api/v1/orgs/:org/settings/supply")[0]?.body).toEqual({
      rule_cover_weeks: 6,
      rule_lookback_weeks: 8,
      service_level: 0.95,
      review_period_weeks: 1,
      default_lead_time_mean_weeks: 2,
      default_lead_time_cv: 0.3,
      holding_cost_rate: 0.25,
      budget_cap: 2500,
      currency: "EUR",
    });
    expect(await screen.findByText(/Last saved/)).toBeInTheDocument();
  });

  it("validates before saving", () => {
    const result = supplyBody({
      rule_cover_weeks: "0",
      rule_lookback_weeks: "8",
      service_level: "100",
      review_period_weeks: "1",
      default_lead_time_mean_weeks: "2",
      default_lead_time_cv: "0.3",
      holding_cost_rate: "25",
      budget_cap: "",
      currency: "euro",
    });
    expect(result.ok).toBe(false);
    if (!result.ok) {
      expect(Object.keys(result.errors).sort()).toEqual([
        "currency",
        "rule_cover_weeks",
        "service_level",
      ]);
    }
  });

  it("is read-only below admin", async () => {
    signedIn("analyst", {
      "GET /api/v1/orgs/:org/settings/supply": () =>
        json(200, supply({ updated_at: "2026-12-01T10:00:00Z" })),
    });
    renderApp(`/orgs/${ORG_A}/data/supply`);
    expect(await screen.findByText(ruleSentence(4, 8))).toBeInTheDocument();
    expect(screen.getByText("Admins and above can change supply settings.")).toBeInTheDocument();
    expect(screen.queryByRole("form", { name: "Supply settings" })).not.toBeInTheDocument();
  });
});
