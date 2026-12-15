"use client";

import { createColumnHelper } from "@tanstack/react-table";
import { ArrowLeftRight, ShieldQuestion } from "lucide-react";
import Link from "next/link";
import { useMemo, useState } from "react";

import { Async } from "@/components/common/async";
import { DataTable } from "@/components/common/data-table";
import { EmptyState } from "@/components/common/empty-state";
import { PageHeader } from "@/components/common/page-header";
import { SkeletonTable } from "@/components/common/skeletons";
import { Button } from "@/components/ui/button";
import { Card, CardHeader } from "@/components/ui/card";
import { Chip, type ChipTone } from "@/components/ui/chip";
import { useCustomerNames } from "@/lib/api/customers";
import { useInvoices } from "@/lib/api/invoices";
import { usePayments } from "@/lib/api/payments";
import { useReviewQueue } from "@/lib/api/reconciliation";
import type { Payment } from "@/lib/api/types";
import { formatDate, formatINR } from "@/lib/format";

import { ReviewSheet } from "./review-sheet";

type Row = Payment & { customer: string; invoices: { id: string; number: string }[] };

const STATUS: Record<Payment["status"], { label: string; tone: ChipTone }> = {
  pending: { label: "Pending", tone: "warn" },
  confirmed: { label: "Received", tone: "paid" },
  failed: { label: "Failed", tone: "danger" },
  refunded: { label: "Refunded", tone: "neutral" },
  cancelled: { label: "Cancelled", tone: "neutral" },
};

const METHOD: Record<string, string> = { razorpay: "Razorpay", bank: "Bank transfer", upi: "UPI", cash: "Cash", cheque: "Cheque" };
const col = createColumnHelper<Row>();

export function PaymentsPage() {
  const payments = usePayments();
  const names = useCustomerNames();
  const invoices = useInvoices();
  const queue = useReviewQueue();
  const [reviewing, setReviewing] = useState<string | null>(null);

  const rows = useMemo<Row[]>(() => {
    const numbers = new Map((invoices.data ?? []).map((i) => [i.id, i.number]));
    return (payments.data ?? []).map((p) => ({
      ...p,
      customer: (p.customer_id && names.get(p.customer_id)) || "Unknown payer",
      invoices: p.allocations.filter((a) => a.status === "active").map((a) => ({ id: a.invoice_id, number: numbers.get(a.invoice_id) ?? "Invoice" })),
    }));
  }, [payments.data, names, invoices.data]);

  const columns = useMemo(
    () => [
      col.accessor((r) => r.captured_at ?? r.created_at, { id: "date", header: "Date", cell: (c) => formatDate(c.getValue()) }),
      col.accessor("customer", { header: "From", cell: (c) => (c.row.original.customer_id ? <Link className="font-medium hover:underline" href={`/customers/${c.row.original.customer_id}`}>{c.getValue()}</Link> : c.getValue()) }),
      col.accessor("invoices", {
        header: "For",
        enableSorting: false,
        cell: (c) =>
          c.getValue().length ? (
            <span className="flex flex-wrap gap-x-2">
              {c.getValue().map((i) => (
                <Link key={i.id} href={`/invoices/${i.id}`} className="text-green-700 hover:underline">
                  {i.number}
                </Link>
              ))}
            </span>
          ) : (
            <span className="text-muted">Not applied yet</span>
          ),
      }),
      col.accessor("method", { header: "Method", cell: (c) => METHOD[c.getValue()] ?? c.getValue() }),
      col.accessor("amount_paise", { header: "Amount", meta: { align: "right" }, cell: (c) => <span className="font-semibold">{formatINR(c.getValue())}</span> }),
      col.accessor("status", { header: "Status", cell: (c) => <Chip tone={STATUS[c.getValue()].tone}>{STATUS[c.getValue()].label}</Chip> }),
    ],
    [],
  );

  const received = rows.filter((r) => r.status === "confirmed").reduce((s, r) => s + r.amount_paise - r.refunded_paise, 0);

  return (
    <>
      <PageHeader title="Payments" sub={payments.data ? `${formatINR(received)} received` : undefined} />
      <div className="flex flex-col gap-5">
        {queue.data && queue.data.length > 0 ? (
          <Card>
            <CardHeader title="Unusual payments to review" sub="Bank credits the matcher couldn't place with confidence. Nothing is recorded until you approve." />
            <ul className="divide-y divide-divider">
              {queue.data.map((t) => (
                <li key={t.id} className="flex items-center gap-3 py-3 first:pt-0 last:pb-0">
                  <ShieldQuestion className="size-5 shrink-0 text-overdue" aria-hidden />
                  <div className="min-w-0 flex-1">
                    <p className="tabular text-sm font-semibold text-green-950">{formatINR(t.amount_paise)}</p>
                    <p className="truncate text-[13px] text-muted">
                      {formatDate(t.booked_at)} · {t.description}
                    </p>
                  </div>
                  <Button size="sm" variant="soft" onClick={() => setReviewing(t.id)}>
                    Review
                  </Button>
                </li>
              ))}
            </ul>
          </Card>
        ) : null}
        <Card>
          <Async query={payments} skeleton={<SkeletonTable />}>
            {() => (
              <DataTable
                label="Payments"
                data={rows}
                columns={columns}
                filters={[
                  { value: "all", label: "All", predicate: () => true },
                  { value: "razorpay", label: "Razorpay", predicate: (r) => r.method === "razorpay" },
                  { value: "bank", label: "Bank & UPI", predicate: (r) => r.method === "bank" || r.method === "upi" },
                  { value: "offline", label: "Cash & cheque", predicate: (r) => r.method === "cash" || r.method === "cheque" },
                  { value: "review", label: "Needs review", predicate: (r) => r.requires_review || r.unapplied_paise > 0 },
                ]}
                search={{ placeholder: "Search payments", text: (r) => `${r.customer} ${r.invoices.map((i) => i.number).join(" ")}` }}
                empty={
                  <EmptyState
                    icon={ArrowLeftRight}
                    title="No payments yet"
                    body="Payments appear here when a customer pays a link or a bank credit is matched to an invoice."
                    action={
                      <Button asChild variant="secondary">
                        <Link href="/invoices">Open invoices</Link>
                      </Button>
                    }
                  />
                }
                mobileCard={(r) => (
                  <div className="rounded-control border border-divider bg-surface p-3">
                    <div className="flex justify-between gap-2">
                      <p className="truncate font-semibold text-green-950">{r.customer}</p>
                      <p className="tabular font-semibold">{formatINR(r.amount_paise)}</p>
                    </div>
                    <p className="mt-0.5 text-xs text-muted">
                      {formatDate(r.captured_at ?? r.created_at)} · {METHOD[r.method] ?? r.method} · {r.invoices.map((i) => i.number).join(", ") || "Not applied yet"}
                    </p>
                    <div className="mt-2">
                      <Chip tone={STATUS[r.status].tone}>{STATUS[r.status].label}</Chip>
                    </div>
                  </div>
                )}
              />
            )}
          </Async>
        </Card>
      </div>
      <ReviewSheet transactionId={reviewing} open={!!reviewing} onOpenChange={(o) => !o && setReviewing(null)} />
    </>
  );
}
