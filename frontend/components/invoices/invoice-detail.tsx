"use client";

import { ArrowLeft, Ban, BellRing, CircleDollarSign, FileCheck2, FileText, Gavel, MessageSquareWarning, Send } from "lucide-react";
import Link from "next/link";
import { useSearchParams } from "next/navigation";
import { useEffect, useRef, useState } from "react";
import { toast } from "sonner";

import { Async, ErrorState } from "@/components/common/async";
import { ConfirmDialog } from "@/components/common/confirm-dialog";
import { PaymentProgress } from "@/components/common/payment-progress";
import { SkeletonCard } from "@/components/common/skeletons";
import { StatusChip } from "@/components/common/status-chip";
import { RiskBadge, RiskWhy } from "@/components/risk/risk-badge";
import { Button } from "@/components/ui/button";
import { Card, CardHeader } from "@/components/ui/card";
import { useCustomer, useSuppliers } from "@/lib/api/customers";
import { useDisputes } from "@/lib/api/disputes";
import { ApiError, errorMessage } from "@/lib/api/errors";
import { useInvoice, useIssueInvoice, usePaymentLinks, useVoidInvoice } from "@/lib/api/invoices";
import { useOrg } from "@/lib/api/org";
import { useRiskMap } from "@/lib/api/risk";
import { displayStatus, type InvoiceDetail } from "@/lib/api/types";
import { can } from "@/lib/auth";
import { daysBetween, formatDate, formatINR, relativeDue } from "@/lib/format";

import { PayLinkCard } from "./pay-link-card";
import { ReminderDialog, type ReminderKind } from "./reminder-dialog";

const METHOD: Record<string, string> = { razorpay: "Razorpay", bank: "Bank transfer", upi: "UPI", cash: "Cash", cheque: "Cheque" };

export function InvoiceDetailView({ id }: { id: string }) {
  const invoice = useInvoice(id, { poll: true });
  if (invoice.error instanceof ApiError && invoice.error.status === 404) {
    return (
      <ErrorState
        title="We couldn't find that invoice"
        error={new Error("It may have been removed, or it belongs to another business. Check the invoice list.")}
      />
    );
  }
  return (
    <Async query={invoice} skeleton={<div className="grid gap-4"><SkeletonCard lines={4} /><SkeletonCard lines={6} /></div>}>
      {() => <Detail invoice={invoice.data!} />}
    </Async>
  );
}

function Detail({ invoice }: { invoice: InvoiceDetail }) {
  const params = useSearchParams();
  const { org, role } = useOrg();
  const receivable = invoice.kind === "receivable";
  const customer = useCustomer(receivable ? (invoice.customer_id ?? "") : "");
  const suppliers = useSuppliers();
  const links = usePaymentLinks(receivable ? invoice.id : "");
  const risk = useRiskMap().get(invoice.id);
  const disputes = useDisputes();
  const issue = useIssueInvoice();
  const voidInvoice = useVoidInvoice();
  const [reminder, setReminder] = useState<ReminderKind | null>(params.get("remind") ? "reminder" : null);

  const partyName = receivable ? customer.data?.name : suppliers.data?.find((s) => s.id === invoice.supplier_id)?.name;
  const status = displayStatus(invoice, { hasLink: (links.data ?? []).some((l) => l.status === "created") });
  const open = invoice.status === "issued" && invoice.payment_status !== "paid";
  const overdueDays = invoice.is_overdue && invoice.due_date ? daysBetween(invoice.due_date, new Date()) : undefined;
  const ageDays = invoice.issue_date ? daysBetween(invoice.issue_date, new Date()) : 0;
  const dispute = (disputes.data ?? []).find((d) => d.invoice_id === invoice.id && !d.resolved_at);

  // Live payment notice while the page is open (the invoice query polls every 5s until paid).
  const lastPaid = useRef(invoice.paid_paise);
  useEffect(() => {
    if (invoice.paid_paise > lastPaid.current) {
      toast.success(`${formatINR(invoice.paid_paise - lastPaid.current)} received from ${partyName ?? "the customer"}`, {
        description: invoice.payment_status === "paid" ? `${invoice.number} is now fully paid.` : `${formatINR(invoice.outstanding_paise)} still to come.`,
      });
    }
    lastPaid.current = invoice.paid_paise;
  }, [invoice.paid_paise, invoice.payment_status, invoice.number, invoice.outstanding_paise, partyName]);

  return (
    <div className="flex flex-col gap-5">
      <Link href={receivable ? "/invoices" : "/payables"} className="inline-flex min-h-11 w-fit items-center gap-1.5 text-sm font-medium text-muted hover:text-text">
        <ArrowLeft className="size-4" aria-hidden /> {receivable ? "Invoices" : "Payables"}
      </Link>

      <div className="flex flex-wrap items-start justify-between gap-4">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-[22px] font-bold text-green-950 md:text-[26px]">{invoice.number}</h1>
            <StatusChip status={status} overdueDays={overdueDays} />
            {receivable && open ? <RiskBadge risk={risk} /> : null}
            {receivable && open ? <RiskWhy risk={risk} /> : null}
          </div>
          <p className="mt-1 text-sm text-muted">
            {receivable && invoice.customer_id ? (
              <Link href={`/customers/${invoice.customer_id}`} className="font-medium text-text hover:underline">
                {partyName ?? "Customer"}
              </Link>
            ) : (
              <span className="font-medium text-text">{partyName ?? "Supplier"}</span>
            )}
            {" · "}{invoice.status === "draft" ? `Draft, dated ${formatDate(invoice.issue_date)}` : `Issued ${formatDate(invoice.issue_date)}`}
          </p>
        </div>
        <div className="flex flex-wrap gap-2">
          {invoice.status === "draft" && can.write(role) ? (
            <Button
              loading={issue.isPending}
              onClick={async () => {
                try {
                  await issue.mutateAsync(invoice.id);
                  toast.success(`${invoice.number} issued`);
                } catch (error) {
                  toast.error(errorMessage(error));
                }
              }}
            >
              <FileCheck2 /> Issue invoice
            </Button>
          ) : null}
          {receivable && open && can.write(role) ? (
            <Button variant="secondary" onClick={() => setReminder("reminder")}>
              <BellRing /> Send reminder
            </Button>
          ) : null}
          {receivable && open && ageDays > 45 && can.write(role) ? (
            <Button variant="secondary" onClick={() => setReminder("msme")}>
              <Gavel /> Send 45-day notice
            </Button>
          ) : null}
          {invoice.status !== "void" && invoice.paid_paise === 0 && can.destroy(role) ? (
            <ConfirmDialog
              trigger={
                <Button variant="ghost" className="text-danger-fg">
                  <Ban /> Cancel invoice
                </Button>
              }
              itemName={invoice.number}
              verb="Cancel"
              consequence="It stays in your records as cancelled and drops out of totals and forecasts. This can't be undone."
              reasonLabel="Why are you cancelling it?"
              onConfirm={async (reason) => {
                await voidInvoice.mutateAsync({ id: invoice.id, reason });
                toast.success(`${invoice.number} cancelled`);
              }}
            />
          ) : null}
        </div>
      </div>

      {dispute ? (
        <div className="flex flex-wrap items-center justify-between gap-3 rounded-card bg-warn-bg px-4 py-3 text-sm text-warn-fg">
          <p className="flex items-center gap-2">
            <MessageSquareWarning className="size-4 shrink-0" aria-hidden /> The customer has raised a query on this invoice. It&apos;s left out of your cash forecast until resolved.
          </p>
          <Button size="sm" variant="secondary" asChild>
            <Link href={`/disputes/${dispute.id}`}>Open dispute</Link>
          </Button>
        </div>
      ) : null}
      {invoice.status === "void" ? (
        <p className="rounded-card bg-green-50 px-4 py-3 text-sm text-muted">
          Cancelled {formatDate(invoice.voided_at)}{invoice.void_reason ? `: ${invoice.void_reason}` : ""}
        </p>
      ) : null}

      <div className="grid grid-cols-1 items-start gap-5 lg:grid-cols-[minmax(0,1fr)_380px]">
        <div className="flex flex-col gap-5">
          <Card>
            <div className="grid grid-cols-1 gap-4 sm:grid-cols-3">
              <Amount label="Total" value={invoice.total_paise} />
              <Amount label="Paid" value={invoice.paid_paise} />
              <Amount label="Still due" value={invoice.outstanding_paise} strong />
            </div>
            <div className="mt-5">
              <PaymentProgress paid={invoice.paid_paise} total={invoice.total_paise} />
            </div>
            <p className={`mt-3 text-sm ${invoice.is_overdue && open ? "font-medium text-danger-fg" : "text-muted"}`}>
              {open ? relativeDue(invoice.due_date) : `Due ${formatDate(invoice.due_date)}`}
              {invoice.due_date && open ? ` · ${formatDate(invoice.due_date)}` : ""}
            </p>
          </Card>

          <Card>
            <CardHeader title="Items" />
            <div className="overflow-x-auto">
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b border-divider text-left">
                    <th scope="col" className="caps py-2 font-semibold text-muted">Item</th>
                    <th scope="col" className="caps py-2 text-right font-semibold text-muted">Qty</th>
                    <th scope="col" className="caps hidden py-2 text-right font-semibold text-muted sm:table-cell">Price</th>
                    <th scope="col" className="caps hidden py-2 text-right font-semibold text-muted sm:table-cell">GST</th>
                    <th scope="col" className="caps py-2 text-right font-semibold text-muted">Amount</th>
                  </tr>
                </thead>
                <tbody className="tabular">
                  {invoice.items.map((item) => (
                    <tr key={item.id} className="border-b border-divider last:border-0">
                      <td className="py-2.5 pr-3">{item.description}</td>
                      <td className="py-2.5 text-right">{item.quantity}</td>
                      <td className="hidden py-2.5 text-right sm:table-cell">{formatINR(item.unit_price_paise)}</td>
                      <td className="hidden py-2.5 text-right sm:table-cell">{item.tax_rate_bps / 100}%</td>
                      <td className="py-2.5 text-right font-medium">{formatINR(item.line_total_paise)}</td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <dl className="tabular mt-4 ml-auto flex max-w-xs flex-col gap-1 text-sm">
              <div className="flex justify-between"><dt className="text-muted">Subtotal</dt><dd>{formatINR(invoice.subtotal_paise)}</dd></div>
              <div className="flex justify-between"><dt className="text-muted">GST</dt><dd>{formatINR(invoice.tax_paise)}</dd></div>
              <div className="flex justify-between font-bold text-green-950"><dt>Total</dt><dd>{formatINR(invoice.total_paise)}</dd></div>
            </dl>
            {invoice.notes ? <p className="mt-4 border-t border-divider pt-4 text-sm text-muted">{invoice.notes}</p> : null}
          </Card>
        </div>

        <div className="flex flex-col gap-5">
          {receivable ? <PayLinkCard invoice={invoice} links={links.data ?? []} customer={customer.data ?? null} /> : null}
          <Card>
            <CardHeader title="Timeline" />
            <Timeline invoice={invoice} />
          </Card>
        </div>
      </div>

      {reminder ? (
        <ReminderDialog
          kind={reminder}
          open
          onOpenChange={(o) => !o && setReminder(null)}
          invoice={invoice}
          customer={customer.data ?? null}
          business={org?.name ?? ""}
        />
      ) : null}
    </div>
  );
}

function Amount({ label, value, strong }: { label: string; value: number; strong?: boolean }) {
  return (
    <div>
      <p className="caps text-muted">{label}</p>
      <p className={`tabular mt-1 text-xl font-bold ${strong ? "text-green-950" : "text-text"}`}>{formatINR(value)}</p>
    </div>
  );
}

function Timeline({ invoice }: { invoice: InvoiceDetail }) {
  const events = [
    { at: invoice.created_at, icon: FileText, text: "Invoice created" },
    ...(invoice.issued_at ? [{ at: invoice.issued_at, icon: Send, text: "Issued to customer" }] : []),
    ...invoice.payments.map((p) => ({
      at: p.allocated_at,
      icon: CircleDollarSign,
      text: `${formatINR(p.amount_paise)} ${p.allocation_status === "reversed" ? "reversed" : "received"} · ${METHOD[p.method] ?? p.method}${p.payment_status !== "confirmed" ? ` (${p.payment_status})` : ""}`,
    })),
    ...(invoice.voided_at ? [{ at: invoice.voided_at, icon: Ban, text: "Cancelled" }] : []),
  ].sort((a, b) => (a.at < b.at ? 1 : -1));
  return (
    <ol className="relative flex flex-col gap-4 border-l border-divider pl-5">
      {events.map((e, i) => (
        <li key={`${e.at}-${i}`} className="relative">
          <span className="absolute -left-[31px] flex size-5 items-center justify-center rounded-full bg-green-100 text-green-800">
            <e.icon className="size-3" aria-hidden />
          </span>
          <p className="text-sm font-medium text-text">{e.text}</p>
          <p className="text-xs text-muted">{formatDate(e.at, "d MMM yyyy, h:mm a")}</p>
        </li>
      ))}
    </ol>
  );
}
