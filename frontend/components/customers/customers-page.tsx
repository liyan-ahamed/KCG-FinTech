"use client";

import { createColumnHelper } from "@tanstack/react-table";
import { UserPlus, Users } from "lucide-react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { useMemo } from "react";

import { Async } from "@/components/common/async";
import { DataTable } from "@/components/common/data-table";
import { EmptyState } from "@/components/common/empty-state";
import { PageHeader } from "@/components/common/page-header";
import { SkeletonTable } from "@/components/common/skeletons";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { useCustomers } from "@/lib/api/customers";
import { useInvoices } from "@/lib/api/invoices";
import { useOrg } from "@/lib/api/org";
import { useLateness } from "@/lib/api/payments";
import type { Customer } from "@/lib/api/types";
import { can } from "@/lib/auth";
import { formatINR, plural } from "@/lib/format";

import { PartyDialog } from "./customer-dialog";

type Row = Customer & { outstanding: number; overdue: number; open: number; late: number | null };
const col = createColumnHelper<Row>();

export function lateLabel(days: number | null | undefined) {
  if (days == null) return "No history yet";
  if (days <= 0) return "Pays on time";
  return `Pays ~${Math.round(days)}d late`;
}

export function CustomersPage() {
  const customers = useCustomers();
  const invoices = useInvoices();
  const late = useLateness(invoices.data);
  const { role } = useOrg();
  const params = useSearchParams();
  const router = useRouter();
  const adding = params.get("new") === "1";

  const rows = useMemo<Row[]>(() => {
    const totals = new Map<string, { outstanding: number; overdue: number; open: number }>();
    for (const i of invoices.data ?? []) {
      if (!i.customer_id || i.status !== "issued" || i.payment_status === "paid") continue;
      const t = totals.get(i.customer_id) ?? { outstanding: 0, overdue: 0, open: 0 };
      t.outstanding += i.outstanding_paise;
      t.open += 1;
      if (i.is_overdue) t.overdue += i.outstanding_paise;
      totals.set(i.customer_id, t);
    }
    return (customers.data ?? []).map((c) => ({ ...c, ...(totals.get(c.id) ?? { outstanding: 0, overdue: 0, open: 0 }), late: late.get(c.id) ?? null }));
  }, [customers.data, invoices.data, late]);

  const columns = useMemo(
    () => [
      col.accessor("name", {
        header: "Customer",
        cell: (c) => (
          <Link href={`/customers/${c.row.original.id}`} className="font-semibold text-green-950 hover:text-green-700 hover:underline">
            {c.getValue()}
          </Link>
        ),
      }),
      col.accessor((r) => r.phone ?? "", { id: "phone", header: "Mobile", cell: (c) => <span className="text-muted">{c.getValue() || "—"}</span> }),
      col.accessor("open", { header: "Open invoices", meta: { align: "right" } }),
      col.accessor("outstanding", { header: "Owes you", meta: { align: "right" }, cell: (c) => <span className="font-semibold">{formatINR(c.getValue())}</span> }),
      col.accessor("overdue", { header: "Overdue", meta: { align: "right" }, cell: (c) => <span className={c.getValue() > 0 ? "font-medium text-danger-fg" : "text-muted"}>{formatINR(c.getValue())}</span> }),
      col.accessor((r) => r.late ?? -999, { id: "late", header: "Payment habit", cell: (c) => <span className="text-muted">{lateLabel(c.row.original.late)}</span> }),
    ],
    [],
  );

  const setAdding = (open: boolean) => router.replace(open ? "/customers?new=1" : "/customers", { scroll: false });

  return (
    <>
      <PageHeader
        title="Customers"
        sub={customers.data ? plural(customers.data.length, "customer") : undefined}
        actions={
          can.write(role) ? (
            <Button onClick={() => setAdding(true)}>
              <UserPlus /> Add customer
            </Button>
          ) : null
        }
      />
      <Card>
        <Async query={customers} skeleton={<SkeletonTable />}>
          {() => (
            <DataTable
              label="Customers"
              data={rows}
              columns={columns}
              filters={[
                { value: "all", label: "All", predicate: () => true },
                { value: "owes", label: "Owe you", predicate: (r) => r.outstanding > 0 },
                { value: "overdue", label: "Overdue", predicate: (r) => r.overdue > 0 },
              ]}
              search={{ placeholder: "Search customers", text: (r) => `${r.name} ${r.phone ?? ""} ${r.gstin ?? ""}` }}
              empty={
                <EmptyState
                  icon={Users}
                  title="No customers yet"
                  body="Add the people and businesses you bill. A name is enough to start."
                  action={can.write(role) ? <Button onClick={() => setAdding(true)}>Add customer</Button> : undefined}
                />
              }
              mobileCard={(r) => (
                <Link href={`/customers/${r.id}`} className="block rounded-control border border-divider bg-surface p-3 active:bg-green-50">
                  <div className="flex justify-between gap-2">
                    <p className="truncate font-semibold text-green-950">{r.name}</p>
                    <p className="tabular font-semibold">{formatINR(r.outstanding)}</p>
                  </div>
                  <p className="mt-0.5 text-xs text-muted">
                    {plural(r.open, "open invoice")} · {lateLabel(r.late)}
                    {r.overdue > 0 ? <span className="text-danger-fg"> · {formatINR(r.overdue)} overdue</span> : null}
                  </p>
                </Link>
              )}
            />
          )}
        </Async>
      </Card>
      <PartyDialog open={adding} onOpenChange={setAdding} onCreated={(c) => router.push(`/customers/${c.id}`)} />
    </>
  );
}
