"use client";

import { ArrowLeft, FilePlus2, Mail, Phone } from "lucide-react";
import Link from "next/link";
import { useMemo } from "react";
import { Bar, BarChart, CartesianGrid, ResponsiveContainer, Tooltip, XAxis, YAxis } from "recharts";

import { Async } from "@/components/common/async";
import { SkeletonCard, SkeletonTable } from "@/components/common/skeletons";
import { InvoiceTable } from "@/components/invoices/invoice-table";
import { Button } from "@/components/ui/button";
import { Card, CardHeader } from "@/components/ui/card";
import { useCustomer } from "@/lib/api/customers";
import { useInvoiceRows } from "@/lib/api/invoice-rows";
import { useOrg } from "@/lib/api/org";
import { useLateness, usePayments } from "@/lib/api/payments";
import { can } from "@/lib/auth";
import { formatDate, formatINR, formatINRCompact } from "@/lib/format";

import { lateLabel } from "./customers-page";

export function CustomerDetailView({ id }: { id: string }) {
  const customer = useCustomer(id);
  const invoices = useInvoiceRows();
  const payments = usePayments();
  const late = useLateness(invoices.data);
  const { role } = useOrg();
  const rows = useMemo(() => invoices.rows.filter((i) => i.customer_id === id), [invoices.rows, id]);

  const history = useMemo(() => {
    const months = new Map<string, number>();
    const now = new Date();
    for (let i = 5; i >= 0; i--) {
      const d = new Date(now.getFullYear(), now.getMonth() - i, 1);
      months.set(formatDate(d, "MMM yy"), 0);
    }
    for (const p of payments.data ?? []) {
      if (p.customer_id !== id || p.status !== "confirmed" || !p.captured_at) continue;
      const key = formatDate(p.captured_at, "MMM yy");
      if (months.has(key)) months.set(key, (months.get(key) ?? 0) + p.amount_paise);
    }
    return [...months].map(([month, paid]) => ({ month, paid }));
  }, [payments.data, id]);

  return (
    <div className="flex flex-col gap-5">
      <Link href="/customers" className="inline-flex min-h-11 w-fit items-center gap-1.5 text-sm font-medium text-muted hover:text-text">
        <ArrowLeft className="size-4" aria-hidden /> Customers
      </Link>
      <Async query={customer} skeleton={<SkeletonCard lines={3} />}>
        {() => {
          const c = customer.data!;
          return (
            <>
              <div className="flex flex-wrap items-start justify-between gap-4">
                <div>
                  <h1 className="text-[22px] font-bold text-green-950 md:text-[26px]">{c.name}</h1>
                  <p className="mt-1 flex flex-wrap gap-x-4 gap-y-1 text-sm text-muted">
                    {c.phone ? (
                      <a href={`tel:${c.phone}`} className="inline-flex items-center gap-1 hover:text-text">
                        <Phone className="size-3.5" aria-hidden /> {c.phone}
                      </a>
                    ) : null}
                    {c.email ? (
                      <a href={`mailto:${c.email}`} className="inline-flex items-center gap-1 hover:text-text">
                        <Mail className="size-3.5" aria-hidden /> {c.email}
                      </a>
                    ) : null}
                    {c.gstin ? <span>GSTIN {c.gstin}</span> : null}
                  </p>
                </div>
                {can.write(role) ? (
                  <Button asChild>
                    <Link href="/invoices/new">
                      <FilePlus2 /> New invoice
                    </Link>
                  </Button>
                ) : null}
              </div>
              <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
                <Stat label="Owes you" value={formatINR(c.balance.outstanding_paise)} />
                <Stat label="Overdue" value={formatINR(c.balance.overdue_paise)} danger={c.balance.overdue_paise > 0} />
                <Stat label="Payment habit" value={lateLabel(late.get(id))} sub={`${c.balance.invoice_count} invoices · ${formatINR(c.balance.total_invoiced_paise)} billed`} />
              </div>
            </>
          );
        }}
      </Async>
      <div className="grid grid-cols-1 items-start gap-5 xl:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
        <Card>
          <CardHeader title="Invoices" />
          <Async query={invoices} skeleton={<SkeletonTable rows={4} />}>
            {() => <InvoiceTable rows={rows} pageSize={8} canCreate={can.write(role)} />}
          </Async>
        </Card>
        <Card>
          <CardHeader title="Payments received" sub="Last 6 months" />
          <div className="h-56" role="img" aria-label={`Payments by month: ${history.map((h) => `${h.month} ${formatINR(h.paid)}`).join(", ")}`}>
            <ResponsiveContainer width="100%" height="100%">
              <BarChart data={history} margin={{ top: 8, right: 4, left: 0, bottom: 0 }}>
                <CartesianGrid stroke="var(--divider)" vertical={false} />
                <XAxis dataKey="month" tick={{ fontSize: 11, fill: "var(--text-muted)" }} tickLine={false} axisLine={false} />
                <YAxis tickFormatter={(v) => formatINRCompact(v)} tick={{ fontSize: 11, fill: "var(--text-muted)" }} tickLine={false} axisLine={false} width={48} />
                <Tooltip formatter={(v) => formatINR(Number(v))} cursor={{ fill: "var(--green-50)" }} contentStyle={{ borderRadius: 10, border: "1px solid var(--border)", fontSize: 12 }} />
                <Bar dataKey="paid" name="Paid" fill="var(--green-500)" radius={[6, 6, 0, 0]} isAnimationActive={false} />
              </BarChart>
            </ResponsiveContainer>
          </div>
        </Card>
      </div>
    </div>
  );
}

function Stat({ label, value, sub, danger }: { label: string; value: string; sub?: string; danger?: boolean }) {
  return (
    <div className="rounded-card border border-border bg-surface p-4">
      <p className="caps text-muted">{label}</p>
      <p className={`tabular mt-1.5 text-lg font-bold ${danger ? "text-danger-fg" : "text-green-950"}`}>{value}</p>
      {sub ? <p className="mt-0.5 text-xs text-muted">{sub}</p> : null}
    </div>
  );
}
