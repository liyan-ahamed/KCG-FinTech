"use client";

import { createColumnHelper } from "@tanstack/react-table";
import { FilePlus2 } from "lucide-react";
import Link from "next/link";
import { useMemo } from "react";

import { DataTable, type FilterChip } from "@/components/common/data-table";
import { EmptyState } from "@/components/common/empty-state";
import { PaymentProgress } from "@/components/common/payment-progress";
import { StatusChip } from "@/components/common/status-chip";
import { RiskBadge } from "@/components/risk/risk-badge";
import { Button } from "@/components/ui/button";
import { displayStatus, type Invoice } from "@/lib/api/types";
import { daysBetween, formatDate, formatINR, relativeDue } from "@/lib/format";
import type { RiskAssessment } from "@/lib/risk";

export type InvoiceRow = Invoice & { party: string; risk: RiskAssessment | null };

const col = createColumnHelper<InvoiceRow>();

function overdueDays(invoice: Invoice) {
  return invoice.is_overdue && invoice.due_date ? daysBetween(invoice.due_date, new Date()) : undefined;
}

export const INVOICE_FILTERS: FilterChip<InvoiceRow>[] = [
  { value: "all", label: "All", predicate: () => true },
  { value: "overdue", label: "Overdue", predicate: (i) => i.status === "issued" && i.is_overdue && i.payment_status !== "paid" },
  { value: "partial", label: "Partly paid", predicate: (i) => i.payment_status === "partially_paid" },
  { value: "unpaid", label: "Unpaid", predicate: (i) => i.status === "issued" && i.payment_status === "unpaid" },
  { value: "draft", label: "Drafts", predicate: (i) => i.status === "draft" },
  { value: "paid", label: "Paid", predicate: (i) => i.payment_status === "paid" },
];

export function InvoiceTable({
  rows,
  filters = INVOICE_FILTERS,
  initialFilter,
  initialSearch,
  pageSize,
  showRisk = true,
  canCreate,
  partyLabel = "Customer",
  basePath = "/invoices",
}: {
  rows: InvoiceRow[];
  filters?: FilterChip<InvoiceRow>[];
  initialFilter?: string;
  initialSearch?: string;
  pageSize?: number;
  showRisk?: boolean;
  canCreate?: boolean;
  partyLabel?: string;
  basePath?: string;
}) {
  const columns = useMemo(
    () => [
      col.accessor("number", {
        header: "Invoice",
        cell: (c) => (
          <Link href={`${basePath}/${c.row.original.id}`} className="font-semibold text-green-950 hover:text-green-700 hover:underline">
            {c.getValue()}
          </Link>
        ),
      }),
      col.accessor("party", { header: partyLabel, cell: (c) => <span className="text-text">{c.getValue()}</span> }),
      col.accessor((r) => r.due_date ?? "", {
        id: "due",
        header: "Due",
        cell: (c) => (
          <span className={c.row.original.is_overdue && c.row.original.payment_status !== "paid" ? "font-medium text-danger-fg" : "text-muted"}>
            {c.row.original.payment_status === "paid" || c.row.original.status !== "issued"
              ? formatDate(c.row.original.due_date)
              : relativeDue(c.row.original.due_date)}
          </span>
        ),
      }),
      col.accessor("total_paise", {
        header: "Amount",
        meta: { align: "right" },
        cell: (c) => (
          <div className="flex flex-col items-end gap-1">
            <span className="font-semibold">{formatINR(c.getValue())}</span>
            {c.row.original.payment_status === "partially_paid" ? (
              <PaymentProgress paid={c.row.original.paid_paise} total={c.row.original.total_paise} compact />
            ) : null}
          </div>
        ),
      }),
      col.accessor((r) => displayStatus(r), {
        id: "status",
        header: "Status",
        cell: (c) => <StatusChip status={c.getValue()} overdueDays={overdueDays(c.row.original)} />,
      }),
      ...(showRisk
        ? [
            col.accessor((r) => r.risk?.score ?? -1, {
              id: "risk",
              header: "Risk",
              cell: (c) => (c.row.original.status === "issued" && c.row.original.payment_status !== "paid" ? <RiskBadge risk={c.row.original.risk} /> : <span className="text-xs text-muted">—</span>),
            }),
          ]
        : []),
    ],
    [showRisk, partyLabel, basePath],
  );

  return (
    <DataTable
      label="Invoices"
      data={rows}
      columns={columns}
      filters={filters}
      initialFilter={initialFilter}
      initialSearch={initialSearch}
      pageSize={pageSize}
      search={{ placeholder: "Search invoices", text: (r) => `${r.number} ${r.party}` }}
      empty={
        <EmptyState
          icon={FilePlus2}
          title="No invoices yet"
          body="Create your first invoice and share a payment link. You'll see it here as soon as it's saved."
          action={
            canCreate ? (
              <Button asChild>
                <Link href="/invoices/new">Create invoice</Link>
              </Button>
            ) : undefined
          }
        />
      }
      mobileCard={(r) => (
        <Link href={`${basePath}/${r.id}`} className="block rounded-control border border-divider bg-surface p-3 active:bg-green-50">
          <div className="flex items-start justify-between gap-2">
            <div className="min-w-0">
              <p className="truncate font-semibold text-green-950">{r.party}</p>
              <p className="text-xs text-muted">
                {r.number} · {r.status === "issued" && r.payment_status !== "paid" ? relativeDue(r.due_date) : formatDate(r.due_date)}
              </p>
            </div>
            <p className="tabular shrink-0 font-semibold">{formatINR(r.total_paise)}</p>
          </div>
          <div className="mt-2 flex flex-wrap items-center gap-2">
            <StatusChip status={displayStatus(r)} overdueDays={overdueDays(r)} />
            {showRisk && r.status === "issued" && r.payment_status !== "paid" && r.risk && r.risk.level !== "low" ? <RiskBadge risk={r.risk} /> : null}
          </div>
        </Link>
      )}
    />
  );
}
