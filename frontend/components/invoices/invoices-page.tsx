"use client";

import { Plus } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";

import { Async } from "@/components/common/async";
import { PageHeader } from "@/components/common/page-header";
import { SkeletonTable } from "@/components/common/skeletons";
import { Button } from "@/components/ui/button";
import { Card } from "@/components/ui/card";
import { useInvoiceRows } from "@/lib/api/invoice-rows";
import { useOrg } from "@/lib/api/org";
import { can } from "@/lib/auth";
import { formatINR } from "@/lib/format";

import { InvoiceTable } from "./invoice-table";

export function InvoicesPage() {
  const params = useSearchParams();
  const q = params.get("q") ?? "";
  const filter = params.get("filter") ?? "all";
  const invoices = useInvoiceRows();
  const { role } = useOrg();
  const open = invoices.rows.filter((i) => i.status === "issued" && i.payment_status !== "paid");
  return (
    <>
      <PageHeader
        title="Invoices"
        sub={invoices.data ? `${formatINR(open.reduce((s, i) => s + i.outstanding_paise, 0))} outstanding across ${open.length} invoices` : undefined}
        actions={
          can.write(role) ? (
            <Button asChild>
              <Link href="/invoices/new">
                <Plus /> New invoice
              </Link>
            </Button>
          ) : null
        }
      />
      <Card>
        <Async query={invoices} skeleton={<SkeletonTable />}>
          {() => <InvoiceTable key={`${q}|${filter}`} rows={invoices.rows} initialSearch={q} initialFilter={filter} canCreate={can.write(role)} />}
        </Async>
      </Card>
    </>
  );
}
