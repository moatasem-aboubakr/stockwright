import { DataTable, type Column } from "../components/Table";

export interface ChartTableColumn<Row> {
  id: string;
  header: string;
  value: (row: Row) => string | number | Date | null | undefined;
  format?: (row: Row) => string;
  numeric?: boolean;
}

/** The data behind a chart as a sortable table: the accessible equivalent of the graphic. */
export function ChartDataTable<Row>({
  caption,
  columns,
  rows,
  rowKey,
}: {
  caption: string;
  columns: readonly ChartTableColumn<Row>[];
  rows: readonly Row[];
  rowKey: (row: Row) => string;
}) {
  const tableColumns: Column<Row>[] = columns.map((column, index) => ({
    id: column.id,
    header: column.header,
    sortValue: column.value,
    numeric: column.numeric ?? false,
    rowHeader: index === 0,
    cell: (row) => {
      if (column.format) return column.format(row);
      const value = column.value(row);
      if (value === null || value === undefined) return "—";
      return value instanceof Date ? value.toLocaleDateString() : String(value);
    },
  }));
  return (
    <DataTable
      caption={caption}
      columns={tableColumns}
      rows={rows}
      rowKey={rowKey}
      density="compact"
      empty="No data."
    />
  );
}
