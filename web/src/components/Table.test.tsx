import { render, screen, within } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { describe, expect, it, vi } from "vitest";

import { ApiError } from "../api/errors";
import { DataTable, sortRows, type Column } from "./Table";

interface Row {
  id: string;
  name: string;
  qty: number | null;
}

const rows: Row[] = [
  { id: "1", name: "Bolts", qty: 30 },
  { id: "2", name: "anchors", qty: null },
  { id: "3", name: "Clamps", qty: 4 },
];

const columns: Column<Row>[] = [
  { id: "name", header: "Name", rowHeader: true, sortValue: (r) => r.name, cell: (r) => r.name },
  {
    id: "qty",
    header: "Quantity",
    numeric: true,
    sortValue: (r) => r.qty,
    cell: (r) => r.qty ?? "—",
  },
  {
    id: "actions",
    header: "Actions",
    hideHeader: true,
    cell: () => <button type="button">Edit</button>,
  },
];

function names(): string[] {
  return screen.getAllByRole("rowheader").map((cell) => cell.textContent);
}

describe("DataTable", () => {
  it("sorts by a column header and exposes aria-sort", async () => {
    render(<DataTable caption="Products" columns={columns} rows={rows} rowKey={(r) => r.id} />);
    expect(screen.getByRole("region", { name: "Products" })).toHaveAttribute("tabindex", "0");
    await userEvent.click(screen.getByRole("button", { name: "Name" }));
    expect(screen.getByRole("columnheader", { name: "Name" })).toHaveAttribute(
      "aria-sort",
      "ascending",
    );
    expect(names()).toEqual(["anchors", "Bolts", "Clamps"]);
    await userEvent.click(screen.getByRole("button", { name: "Name" }));
    expect(screen.getByRole("columnheader", { name: "Name" })).toHaveAttribute(
      "aria-sort",
      "descending",
    );
    expect(names()).toEqual(["Clamps", "Bolts", "anchors"]);
  });

  it("keeps missing values last in both directions", () => {
    const asc = sortRows(rows, columns, { columnId: "qty", direction: "ascending" });
    const desc = sortRows(rows, columns, { columnId: "qty", direction: "descending" });
    expect(asc.map((r) => r.id)).toEqual(["3", "1", "2"]);
    expect(desc.map((r) => r.id)).toEqual(["1", "3", "2"]);
  });

  it("delegates sorting when controlled", async () => {
    const onSortChange = vi.fn();
    render(
      <DataTable
        caption="Products"
        columns={columns}
        rows={rows}
        rowKey={(r) => r.id}
        sort={{ columnId: "qty", direction: "ascending" }}
        onSortChange={onSortChange}
      />,
    );
    expect(names()).toEqual(["Bolts", "anchors", "Clamps"]);
    await userEvent.click(screen.getByRole("button", { name: "Quantity" }));
    expect(onSortChange).toHaveBeenCalledWith({ columnId: "qty", direction: "descending" });
  });

  it("shows loading, empty and error states in place of rows", async () => {
    const onRetry = vi.fn();
    const { rerender } = render(
      <DataTable
        caption="Products"
        columns={columns}
        rows={undefined}
        rowKey={(r) => r.id}
        loading
      />,
    );
    expect(screen.getByRole("table")).toHaveAttribute("aria-busy", "true");
    rerender(
      <DataTable
        caption="Products"
        columns={columns}
        rows={[]}
        rowKey={(r) => r.id}
        empty="No products yet."
      />,
    );
    expect(screen.getByText("No products yet.")).toBeInTheDocument();
    rerender(
      <DataTable
        caption="Products"
        columns={columns}
        rows={undefined}
        rowKey={(r) => r.id}
        error={new ApiError({ status: 503, code: "database_unavailable", message: "x" })}
        onRetry={onRetry}
      />,
    );
    const alert = screen.getByRole("alert");
    expect(alert).toHaveTextContent(/temporarily unavailable/);
    await userEvent.click(within(alert).getByRole("button", { name: "Try again" }));
    expect(onRetry).toHaveBeenCalledOnce();
  });

  it("keeps hidden headers available to assistive technology", () => {
    render(<DataTable caption="Products" columns={columns} rows={rows} rowKey={(r) => r.id} />);
    expect(screen.getByRole("columnheader", { name: "Actions" })).toBeInTheDocument();
  });
});
