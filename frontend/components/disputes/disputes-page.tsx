"use client";

import { createColumnHelper } from "@tanstack/react-table";
import { MessageSquareWarning } from "lucide-react";
import Link from "next/link";
import { useMemo } from "react";

import { Async } from "@/components/common/async";
import { DataTable } from "@/components/common/data-table";
import { EmptyState } from "@/components/common/empty-state";
import { PageHeader } from "@/components/common/page-header";
import { SkeletonTable } from "@/components/common/skeletons";
import { Card } from "@/components/ui/card";
import { Chip } from "@/components/ui/chip";
import { useCustomerNames } from "@/lib/api/customers";
import { useDisputes } from "@/lib/api/disputes";
import { useInvoices } from "@/lib/api/invoices";
import type { Dispute } from "@/lib/api/types";
import { formatDate, formatINR } from "@/lib/format";

import { DISPUTE_CATEGORY, DISPUTE_STATUS, isOpenDispute } from "./labels";

type Row = Dispute & { customer: string; invoice: string };
const col = createColumnHelper<Row>();

export function DisputesPage() {
  const disputes = useDisputes();
  const names = useCustomerNames();
  const invoices = useInvoices();
  const rows = useMemo<Row[]>(() => {
    const numbers = new Map((invoices.data ?? []).map((i) => [i.id, i.number]));
    return (disputes.data ?? []).map((d) => ({ ...d, customer: names.get(d.customer_id) ?? "Customer", invoice: numbers.get(d.invoice_id) ?? "Invoice" }));
  }, [disputes.data, names, invoices.data]);
  const open = rows.filter(isOpenDispute);

  const columns = useMemo(
    () => [
      col.accessor("customer", {
        header: "Customer",
        cell: (c) => (
          <Link href={`/disputes/${c.row.original.id}`} className="font-semibold text-green-950 hover:text-green-700 hover:underline">
            {c.getValue()}
          </Link>
        ),
      }),
      col.accessor("invoice", { header: "Invoice", cell: (c) => <Link href={`/invoices/${c.row.original.invoice_id}`} className="text-green-700 hover:underline">{c.getValue()}</Link> }),
      col.accessor("category", { header: "About", cell: (c) => DISPUTE_CATEGORY[c.getValue()] }),
      col.accessor((r) => r.disputed_amount_paise ?? 0, { id: "amount", header: "Amount", meta: { align: "right" }, cell: (c) => (c.getValue() ? formatINR(c.getValue()) : "—") }),
      col.accessor((r) => r.last_activity_at ?? r.created_at, { id: "activity", header: "Last update", cell: (c) => formatDate(c.getValue(), "d MMM") }),
      col.accessor("status", { header: "Status", cell: (c) => <Chip tone={DISPUTE_STATUS[c.getValue()].tone} dot={isOpenDispute(c.row.original)}>{DISPUTE_STATUS[c.getValue()].label}</Chip> }),
    ],
    [],
  );

  return (
    <>
      <PageHeader
        title="Disputes"
        sub={disputes.data ? `${open.length} open · ${formatINR(open.reduce((s, d) => s + (d.disputed_amount_paise ?? 0), 0))} on hold and left out of your forecast` : undefined}
      />
      <Card>
        <Async query={disputes} skeleton={<SkeletonTable />}>
          {() => (
            <DataTable
              label="Disputes"
              data={rows}
              columns={columns}
              filters={[
                { value: "open", label: "Open", predicate: isOpenDispute },
                { value: "all", label: "All", predicate: () => true },
                { value: "closed", label: "Closed", predicate: (d) => !isOpenDispute(d) },
              ]}
              search={{ placeholder: "Search disputes", text: (r) => `${r.customer} ${r.invoice} ${r.reason}` }}
              empty={
                <EmptyState
                  icon={MessageSquareWarning}
                  title="No disputes"
                  body="When a customer questions an invoice from their payment page, it shows up here so you can reply."
                  action={<Link href="/invoices" className="text-sm font-semibold text-green-700 hover:underline">Open invoices</Link>}
                />
              }
              mobileCard={(r) => (
                <Link href={`/disputes/${r.id}`} className="block rounded-control border border-divider bg-surface p-3 active:bg-green-50">
                  <div className="flex justify-between gap-2">
                    <p className="truncate font-semibold text-green-950">{r.customer}</p>
                    <Chip tone={DISPUTE_STATUS[r.status].tone}>{DISPUTE_STATUS[r.status].label}</Chip>
                  </div>
                  <p className="mt-0.5 text-xs text-muted">
                    {r.invoice} · {DISPUTE_CATEGORY[r.category]}
                    {r.disputed_amount_paise ? ` · ${formatINR(r.disputed_amount_paise)}` : ""}
                  </p>
                </Link>
              )}
            />
          )}
        </Async>
      </Card>
    </>
  );
}
