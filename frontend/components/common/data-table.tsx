"use client";

import {
  flexRender,
  getCoreRowModel,
  getPaginationRowModel,
  getSortedRowModel,
  useReactTable,
  type ColumnDef,
  type SortingState,
} from "@tanstack/react-table";
import { ArrowDown, ArrowUp, ChevronLeft, ChevronRight, Search } from "lucide-react";
import { useMemo, useState, type ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/field";
import { cn } from "@/lib/cn";

export interface FilterChip<T> {
  value: string;
  label: string;
  predicate: (row: T) => boolean;
}

/** Table on ≥768px, stacked cards below; sort, filter chips, search and pagination. */
export function DataTable<T>({
  data,
  columns,
  filters,
  search,
  mobileCard,
  empty,
  filteredEmpty,
  pageSize = 10,
  label,
  initialFilter,
  initialSearch,
}: {
  data: T[];
  // eslint-disable-next-line @typescript-eslint/no-explicit-any
  columns: ColumnDef<T, any>[];
  filters?: FilterChip<T>[];
  search?: { placeholder: string; text: (row: T) => string };
  mobileCard: (row: T) => ReactNode;
  empty: ReactNode;
  filteredEmpty?: (clear: () => void) => ReactNode;
  pageSize?: number;
  label: string;
  initialFilter?: string;
  initialSearch?: string;
}) {
  const [filter, setFilter] = useState(initialFilter ?? filters?.[0]?.value ?? "");
  const [term, setTerm] = useState(initialSearch ?? "");
  const [sorting, setSorting] = useState<SortingState>([]);
  const rows = useMemo(() => {
    const chip = filters?.find((f) => f.value === filter);
    const needle = term.trim().toLowerCase();
    return data.filter((row) => (!chip || chip.predicate(row)) && (!needle || !search || search.text(row).toLowerCase().includes(needle)));
  }, [data, filter, filters, term, search]);

  const table = useReactTable({
    data: rows,
    columns,
    state: { sorting },
    onSortingChange: setSorting,
    getCoreRowModel: getCoreRowModel(),
    getSortedRowModel: getSortedRowModel(),
    getPaginationRowModel: getPaginationRowModel(),
    initialState: { pagination: { pageSize } },
    autoResetPageIndex: true,
  });

  const clear = () => {
    setFilter(filters?.[0]?.value ?? "");
    setTerm("");
  };

  if (data.length === 0) return <>{empty}</>;
  const pageRows = table.getRowModel().rows;

  return (
    <div>
      {filters || search ? (
        <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
          {filters ? (
            <div role="group" aria-label={`Filter ${label}`} className="flex flex-wrap gap-2">
              {filters.map((f) => {
                const count = data.filter(f.predicate).length;
                return (
                  <button
                    key={f.value}
                    type="button"
                    aria-pressed={filter === f.value}
                    onClick={() => setFilter(f.value)}
                    className={cn(
                      "min-h-9 rounded-full border px-3.5 text-[13px] font-medium transition-colors",
                      filter === f.value ? "border-green-900 bg-green-900 text-white" : "border-border bg-surface text-text hover:bg-green-50",
                    )}
                  >
                    {f.label} <span className="tabular opacity-75">{count}</span>
                  </button>
                );
              })}
            </div>
          ) : (
            <span />
          )}
          {search ? (
            <div className="relative w-full sm:w-64">
              <Search className="pointer-events-none absolute left-3 top-1/2 size-4 -translate-y-1/2 text-muted" aria-hidden />
              <Input aria-label={search.placeholder} placeholder={search.placeholder} className="pl-9" value={term} onChange={(e) => setTerm(e.target.value)} />
            </div>
          ) : null}
        </div>
      ) : null}

      {rows.length === 0 ? (
        filteredEmpty ? (
          filteredEmpty(clear)
        ) : (
          <div className="py-10 text-center text-sm text-muted">
            Nothing matches these filters.{" "}
            <Button variant="link" onClick={clear}>
              Clear filters
            </Button>
          </div>
        )
      ) : (
        <>
          <div className="hidden overflow-x-auto md:block">
            <table className="w-full text-left text-sm" aria-label={label}>
              <thead>
                {table.getHeaderGroups().map((group) => (
                  <tr key={group.id} className="border-b border-divider">
                    {group.headers.map((header) => {
                      const sorted = header.column.getIsSorted();
                      const meta = header.column.columnDef.meta as { align?: "right" } | undefined;
                      return (
                        <th
                          key={header.id}
                          scope="col"
                          aria-sort={sorted === "asc" ? "ascending" : sorted === "desc" ? "descending" : undefined}
                          className={cn("caps px-3 py-2.5 font-semibold text-muted", meta?.align === "right" && "text-right")}
                        >
                          {header.column.getCanSort() ? (
                            <button
                              type="button"
                              onClick={header.column.getToggleSortingHandler()}
                              className={cn("inline-flex min-h-8 items-center gap-1 uppercase hover:text-text", meta?.align === "right" && "flex-row-reverse")}
                            >
                              {flexRender(header.column.columnDef.header, header.getContext())}
                              {sorted === "asc" ? <ArrowUp className="size-3" /> : sorted === "desc" ? <ArrowDown className="size-3" /> : null}
                            </button>
                          ) : (
                            flexRender(header.column.columnDef.header, header.getContext())
                          )}
                        </th>
                      );
                    })}
                  </tr>
                ))}
              </thead>
              <tbody>
                {pageRows.map((row) => (
                  <tr key={row.id} className="border-b border-divider last:border-0 hover:bg-bg/60">
                    {row.getVisibleCells().map((cell) => {
                      const meta = cell.column.columnDef.meta as { align?: "right" } | undefined;
                      return (
                        <td key={cell.id} className={cn("px-3 py-3 align-middle", meta?.align === "right" && "tabular text-right")}>
                          {flexRender(cell.column.columnDef.cell, cell.getContext())}
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          <ul className="flex flex-col gap-2 md:hidden" aria-label={label}>
            {pageRows.map((row) => (
              <li key={row.id}>{mobileCard(row.original)}</li>
            ))}
          </ul>
          {table.getPageCount() > 1 ? (
            <nav className="mt-4 flex items-center justify-between gap-2 text-sm text-muted" aria-label={`${label} pages`}>
              <span className="tabular">
                Page {table.getState().pagination.pageIndex + 1} of {table.getPageCount()} · {rows.length} total
              </span>
              <div className="flex gap-2">
                <Button variant="secondary" size="sm" onClick={() => table.previousPage()} disabled={!table.getCanPreviousPage()}>
                  <ChevronLeft /> Previous
                </Button>
                <Button variant="secondary" size="sm" onClick={() => table.nextPage()} disabled={!table.getCanNextPage()}>
                  Next <ChevronRight />
                </Button>
              </div>
            </nav>
          ) : null}
        </>
      )}
    </div>
  );
}
