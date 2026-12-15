"use client";

import { CalendarPlus, Check, Receipt, Repeat } from "lucide-react";
import { useRouter, useSearchParams } from "next/navigation";
import { useState } from "react";
import { toast } from "sonner";

import { Async } from "@/components/common/async";
import { EmptyState } from "@/components/common/empty-state";
import { PageHeader } from "@/components/common/page-header";
import { SkeletonCard, SkeletonTable } from "@/components/common/skeletons";
import { InvoiceForm } from "@/components/invoices/invoice-form";
import { InvoiceTable } from "@/components/invoices/invoice-table";
import { Button } from "@/components/ui/button";
import { Card, CardHeader } from "@/components/ui/card";
import { Dialog, SheetContent } from "@/components/ui/dialog";
import { errorMessage } from "@/lib/api/errors";
import { useMarkObligationPaid, useObligations } from "@/lib/api/finance";
import { useInvoiceRows } from "@/lib/api/invoice-rows";
import { useOrg } from "@/lib/api/org";
import { can } from "@/lib/auth";
import { formatINR, relativeDue } from "@/lib/format";

import { CATEGORY_LABEL, ObligationDialog } from "./obligation-dialog";

export function PayablesPage() {
  const bills = useInvoiceRows({ kind: "payable" });
  const obligations = useObligations();
  const markPaid = useMarkObligationPaid();
  const { role } = useOrg();
  const params = useSearchParams();
  const router = useRouter();
  const [adding, setAdding] = useState(false);
  const recording = params.get("new") === "1";
  const finance = can.finance(role);
  const openBills = bills.rows.filter((b) => b.status === "issued" && b.payment_status !== "paid");
  const planned = (obligations.data ?? []).reduce((s, o) => s + o.amount_paise, 0);

  return (
    <>
      <PageHeader
        title="Payables"
        sub={bills.data && obligations.data ? `${formatINR(openBills.reduce((s, b) => s + b.outstanding_paise, 0))} in bills · ${formatINR(planned)} planned` : undefined}
        actions={
          finance ? (
            <>
              <Button variant="secondary" onClick={() => setAdding(true)}>
                <CalendarPlus /> Add upcoming payment
              </Button>
              <Button onClick={() => router.replace("/payables?new=1", { scroll: false })}>
                <Receipt /> Record a bill
              </Button>
            </>
          ) : null
        }
      />
      <div className="grid grid-cols-1 items-start gap-5 xl:grid-cols-[minmax(0,3fr)_minmax(0,2fr)]">
        <Card>
          <CardHeader title="Supplier bills" />
          <Async query={bills} skeleton={<SkeletonTable rows={4} />}>
            {() =>
              bills.rows.length === 0 ? (
                <EmptyState
                  icon={Receipt}
                  title="No supplier bills yet"
                  body="Record bills you need to pay so the forecast knows what's going out."
                  action={finance ? <Button onClick={() => router.replace("/payables?new=1", { scroll: false })}>Record a bill</Button> : undefined}
                />
              ) : (
                <InvoiceTable rows={bills.rows} showRisk={false} partyLabel="Supplier" pageSize={8} />
              )
            }
          </Async>
        </Card>
        <Card>
          <CardHeader title="Upcoming payments" sub="Included in your cash forecast" />
          <Async query={obligations} skeleton={<SkeletonCard lines={5} />}>
            {() =>
              obligations.data!.length === 0 ? (
                <EmptyState
                  icon={CalendarPlus}
                  title="Nothing planned"
                  body="Add salaries, rent and EMIs so your days-of-cash figure is realistic."
                  action={finance ? <Button variant="secondary" onClick={() => setAdding(true)}>Add upcoming payment</Button> : undefined}
                />
              ) : (
                <ul className="divide-y divide-divider">
                  {[...obligations.data!]
                    .sort((a, b) => (a.due_date < b.due_date ? -1 : 1))
                    .map((o) => (
                      <li key={o.id} className="flex items-center gap-3 py-3 first:pt-0 last:pb-0">
                        <div className="min-w-0 flex-1">
                          <p className="truncate text-sm font-semibold text-green-950">{o.description}</p>
                          <p className="flex items-center gap-1 text-[13px] text-muted">
                            {CATEGORY_LABEL[o.category] ?? o.category} · {relativeDue(o.due_date)}
                            {o.recurrence !== "none" ? (
                              <span className="inline-flex items-center gap-0.5">
                                · <Repeat className="size-3" aria-hidden /> {o.recurrence}
                              </span>
                            ) : null}
                          </p>
                        </div>
                        <span className="tabular text-sm font-semibold">{formatINR(o.amount_paise)}</span>
                        {finance ? (
                          <Button
                            size="sm"
                            variant="soft"
                            aria-label={`Mark ${o.description} as paid`}
                            loading={markPaid.isPending && markPaid.variables === o.id}
                            onClick={async () => {
                              try {
                                await markPaid.mutateAsync(o.id);
                                toast.success(`${o.description} marked as paid`);
                              } catch (error) {
                                toast.error(errorMessage(error));
                              }
                            }}
                          >
                            <Check /> Paid
                          </Button>
                        ) : null}
                      </li>
                    ))}
                </ul>
              )
            }
          </Async>
        </Card>
      </div>
      <ObligationDialog open={adding} onOpenChange={setAdding} />
      <Dialog open={recording} onOpenChange={(o) => !o && router.replace("/payables", { scroll: false })}>
        <SheetContent title="Record a supplier bill" description="It's added to what you owe and to the cash forecast.">
          <InvoiceForm kind="payable" onDone={() => router.replace("/payables", { scroll: false })} />
        </SheetContent>
      </Dialog>
    </>
  );
}
