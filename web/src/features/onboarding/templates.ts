/**
 * The CSV templates of the ingest contract (ARCHITECTURE §3.3, ml/data/contracts.py), generated in the
 * browser. Headers match the server's column names exactly; headers are matched ignoring case and
 * surrounding spaces, and any column outside the template rejects the file. The downloaded files hold the
 * header row only: the column reference on the page shows the format of each column.
 */
import type { UploadKind } from "../product/types";

export interface TemplateColumn {
  name: string;
  required: boolean;
  format: string;
  description: string;
}

export interface Template {
  kind: UploadKind;
  title: string;
  filename: string;
  summary: string;
  columns: readonly TemplateColumn[];
}

export const TEMPLATES: Record<UploadKind, Template> = {
  orders: {
    kind: "orders",
    title: "Order lines",
    filename: "stockwright-orders-template.csv",
    summary:
      "Your sales history, one row per order line. Upload at least a year if you can; the backtest says how many weeks it needs if there are too few.",
    columns: [
      {
        name: "order_id",
        required: true,
        format: "Text",
        description:
          "The order or invoice the line belongs to. Re-uploading an order id is caught.",
      },
      {
        name: "sku",
        required: true,
        format: "Text",
        description: "Your product code.",
      },
      {
        name: "ordered_at",
        required: true,
        format: "ISO 8601 date or time, e.g. 2026-11-30 or 2026-11-30T14:05:00Z",
        description: "When the order was placed. Offsets are converted to UTC.",
      },
      {
        name: "quantity",
        required: true,
        format: "Number, not zero",
        description: "Units sold. Negative quantities are treated as cancellations or returns.",
      },
      {
        name: "unit_price",
        required: true,
        format: "Number above zero",
        description: "Selling price per unit, in your currency.",
      },
      {
        name: "customer_id",
        required: false,
        format: "Text",
        description:
          "Optional. Replaced by a keyed one-way reference on arrival; the original is never stored.",
      },
    ],
  },
  products: {
    kind: "products",
    title: "Products",
    filename: "stockwright-products-template.csv",
    summary:
      "Costs and supply constraints per SKU. A blank optional cell keeps the value already stored.",
    columns: [
      { name: "sku", required: true, format: "Text", description: "Your product code." },
      { name: "description", required: false, format: "Text", description: "Product name." },
      {
        name: "unit_cost",
        required: false,
        format: "Number above zero",
        description: "What you pay per unit. Without it, costs are simulated and labelled.",
      },
      {
        name: "unit_price",
        required: false,
        format: "Number above zero",
        description: "Your list price per unit.",
      },
      {
        name: "moq",
        required: false,
        format: "Whole number, 1 or more",
        description: "Minimum order quantity from the supplier.",
      },
      {
        name: "case_pack",
        required: false,
        format: "Whole number, 1 or more",
        description: "Orders are rounded up to whole cases of this size.",
      },
      {
        name: "lead_time_mean_weeks",
        required: false,
        format: "Number, above 0 and at most 52",
        description: "Average weeks from ordering to receiving.",
      },
      {
        name: "lead_time_cv",
        required: false,
        format: "Number from 0 to 3",
        description:
          "How much the lead time varies (standard deviation divided by the mean). 0 means always on time.",
      },
    ],
  },
  inventory: {
    kind: "inventory",
    title: "Inventory snapshot",
    filename: "stockwright-inventory-template.csv",
    summary: "Stock levels on a given day. Order proposals need a snapshot for each SKU.",
    columns: [
      { name: "sku", required: true, format: "Text", description: "Your product code." },
      {
        name: "as_of",
        required: true,
        format: "ISO 8601 date, e.g. 2026-12-06",
        description: "The day the stock was counted.",
      },
      {
        name: "on_hand",
        required: true,
        format: "Number, 0 or more",
        description: "Units in stock.",
      },
      {
        name: "on_order",
        required: false,
        format: "Number, 0 or more",
        description: "Units ordered but not yet received. Blank means 0.",
      },
    ],
  },
};

/** The template's CSV text: the header row, CRLF-terminated (RFC 4180), no byte-order mark. */
export function templateCsv(kind: UploadKind): string {
  return `${TEMPLATES[kind].columns.map((column) => column.name).join(",")}\r\n`;
}

/** The template as a downloadable Blob. */
export function templateBlob(kind: UploadKind): Blob {
  return new Blob([templateCsv(kind)], { type: "text/csv;charset=utf-8" });
}
