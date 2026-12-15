"use client";

import { ArrowLeft, FileText, HelpCircle, Info, Send } from "lucide-react";
import Link from "next/link";
import { useState } from "react";
import { toast } from "sonner";

import { Async } from "@/components/common/async";
import { SkeletonCard } from "@/components/common/skeletons";
import { Button } from "@/components/ui/button";
import { Card, CardHeader } from "@/components/ui/card";
import { Chip } from "@/components/ui/chip";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { Field, Textarea } from "@/components/ui/field";
import { useCustomerNames } from "@/lib/api/customers";
import { useDispute, useDisputeAction } from "@/lib/api/disputes";
import { errorMessage } from "@/lib/api/errors";
import { useInvoice } from "@/lib/api/invoices";
import { useOrg } from "@/lib/api/org";
import type { DisputeDetail } from "@/lib/api/types";
import { can } from "@/lib/auth";
import { cn } from "@/lib/cn";
import { formatDate, formatINR } from "@/lib/format";

import { DISPUTE_CATEGORY, DISPUTE_STATUS, isOpenDispute } from "./labels";

export function DisputeDetailView({ id }: { id: string }) {
  const dispute = useDispute(id);
  return (
    <div className="flex flex-col gap-5">
      <Link href="/disputes" className="inline-flex min-h-11 w-fit items-center gap-1.5 text-sm font-medium text-muted hover:text-text">
        <ArrowLeft className="size-4" aria-hidden /> Disputes
      </Link>
      <Async query={dispute} skeleton={<SkeletonCard lines={8} />}>
        {() => <Detail data={dispute.data!} />}
      </Async>
    </div>
  );
}

function Detail({ data }: { data: DisputeDetail }) {
  const d = data.dispute;
  const names = useCustomerNames();
  const invoice = useInvoice(d.invoice_id);
  const action = useDisputeAction(d.id);
  const { role } = useOrg();
  const [reply, setReply] = useState("");
  const [replyError, setReplyError] = useState<string>();
  const [closing, setClosing] = useState<"resolved" | "rejected" | null>(null);
  const open = isOpenDispute(d);
  const customer = names.get(d.customer_id) ?? "Customer";
  const writable = can.write(role);

  const send = async (kind: "message" | "request_info") => {
    if (!reply.trim()) return setReplyError(kind === "message" ? "Write a reply first." : "Say what you need from the customer.");
    try {
      await action.mutateAsync({ kind, body: reply.trim() });
      toast.success(kind === "message" ? "Reply sent" : "Request sent to the customer");
      setReply("");
    } catch (error) {
      toast.error(errorMessage(error));
    }
  };

  return (
    <>
      <div className="flex flex-wrap items-start justify-between gap-4">
        <div>
          <div className="flex flex-wrap items-center gap-2">
            <h1 className="text-[22px] font-bold text-green-950 md:text-[26px]">{DISPUTE_CATEGORY[d.category]}</h1>
            <Chip tone={DISPUTE_STATUS[d.status].tone} dot={open}>
              {DISPUTE_STATUS[d.status].label}
            </Chip>
          </div>
          <p className="mt-1 text-sm text-muted">
            <Link href={`/customers/${d.customer_id}`} className="font-medium text-text hover:underline">
              {customer}
            </Link>{" "}
            · raised {formatDate(d.created_at)} by {d.raised_by_type === "customer" ? "the customer" : "your team"}
          </p>
        </div>
        {open && writable ? (
          <div className="flex flex-wrap gap-2">
            {d.status === "open" ? (
              <Button
                variant="secondary"
                loading={action.isPending && action.variables?.kind === "review"}
                onClick={async () => {
                  try {
                    await action.mutateAsync({ kind: "review" });
                    toast.success("Marked as reviewing");
                  } catch (error) {
                    toast.error(errorMessage(error));
                  }
                }}
              >
                Start review
              </Button>
            ) : null}
            {can.finance(role) ? (
              <>
                <Button variant="secondary" onClick={() => setClosing("rejected")}>
                  Close without change
                </Button>
                <Button onClick={() => setClosing("resolved")}>Resolve</Button>
              </>
            ) : null}
          </div>
        ) : null}
      </div>

      {open ? (
        <p className="flex gap-2 rounded-card bg-warn-bg px-4 py-3 text-sm text-warn-fg">
          <Info className="mt-0.5 size-4 shrink-0" aria-hidden /> While this is open, {d.disputed_amount_paise ? formatINR(d.disputed_amount_paise) : "the invoice"} is left out of your cash forecast.
        </p>
      ) : d.resolution_reason ? (
        <p className="rounded-card bg-green-50 px-4 py-3 text-sm text-green-900">
          Closed {formatDate(d.resolved_at)}: {d.resolution_reason}
        </p>
      ) : null}

      <div className="grid grid-cols-1 items-start gap-5 lg:grid-cols-[minmax(0,1fr)_340px]">
        <Card>
          <CardHeader title="Conversation" />
          <ol className="flex flex-col gap-3" aria-label="Messages">
            <Bubble side="customer" who={customer} at={d.created_at} body={d.reason} />
            {data.messages.map((m) => (
              <Bubble key={m.id} side={m.sender_type} who={m.sender_type === "customer" ? customer : m.sender_type === "staff" ? "You" : "CashBridge"} at={m.created_at} body={m.body} />
            ))}
          </ol>
          {open && writable ? (
            <div className="mt-5 border-t border-divider pt-4">
              <Field label="Your reply" error={replyError} hint="The customer sees this on their payment page.">
                {(p) => (
                  <Textarea
                    {...p}
                    rows={3}
                    value={reply}
                    onChange={(e) => {
                      setReply(e.target.value);
                      setReplyError(undefined);
                    }}
                  />
                )}
              </Field>
              <div className="mt-3 flex flex-wrap gap-2">
                <Button loading={action.isPending && action.variables?.kind === "message"} onClick={() => send("message")}>
                  <Send /> Send reply
                </Button>
                <Button variant="secondary" loading={action.isPending && action.variables?.kind === "request_info"} onClick={() => send("request_info")}>
                  <HelpCircle /> Ask for information
                </Button>
              </div>
            </div>
          ) : null}
        </Card>
        <div className="flex flex-col gap-5">
          <Card>
            <CardHeader title="Invoice" />
            {invoice.data ? (
              <dl className="tabular flex flex-col gap-2 text-sm">
                <Row label="Number">
                  <Link href={`/invoices/${invoice.data.id}`} className="font-semibold text-green-700 hover:underline">
                    {invoice.data.number}
                  </Link>
                </Row>
                <Row label="Total">{formatINR(invoice.data.total_paise)}</Row>
                <Row label="Still due">{formatINR(invoice.data.outstanding_paise)}</Row>
                <Row label="In dispute">{d.disputed_amount_paise ? formatINR(d.disputed_amount_paise) : "Whole invoice"}</Row>
                {d.expected_payment_date ? <Row label="Customer expects to pay">{formatDate(d.expected_payment_date)}</Row> : null}
              </dl>
            ) : (
              <SkeletonCard lines={3} />
            )}
          </Card>
          {data.documents.length ? (
            <Card>
              <CardHeader title="Documents" />
              <ul className="flex flex-col gap-2 text-sm">
                {data.documents.map((doc) => (
                  <li key={doc.id} className="flex items-center gap-2">
                    <FileText className="size-4 text-muted" aria-hidden />
                    <span className="truncate">{doc.filename}</span>
                    <span className="ml-auto text-xs text-muted">{doc.source === "customer" ? "From customer" : "Yours"}</span>
                  </li>
                ))}
              </ul>
            </Card>
          ) : null}
        </div>
      </div>
      {closing ? <CloseDialog kind={closing} onClose={() => setClosing(null)} onConfirm={(reason) => action.mutateAsync({ kind: "resolve", resolution: closing, reason })} /> : null}
    </>
  );
}

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex justify-between gap-3">
      <dt className="text-muted">{label}</dt>
      <dd className="text-right font-medium">{children}</dd>
    </div>
  );
}

function Bubble({ side, who, at, body }: { side: "customer" | "staff" | "system"; who: string; at: string; body: string }) {
  return (
    <li className={cn("flex flex-col", side === "staff" ? "items-end" : "items-start", side === "system" && "items-center")}>
      <div
        className={cn(
          "max-w-[85%] rounded-card px-4 py-2.5 text-sm",
          side === "staff" ? "bg-green-700 text-white" : side === "customer" ? "bg-green-50 text-text" : "bg-transparent text-xs text-muted",
        )}
      >
        {body}
      </div>
      <p className="mt-1 text-[11px] text-muted">
        {who} · {formatDate(at, "d MMM, h:mm a")}
      </p>
    </li>
  );
}

function CloseDialog({ kind, onClose, onConfirm }: { kind: "resolved" | "rejected"; onClose: () => void; onConfirm: (reason: string) => Promise<unknown> }) {
  const [reason, setReason] = useState("");
  const [error, setError] = useState<string>();
  const [busy, setBusy] = useState(false);
  return (
    <Dialog open onOpenChange={(o) => !o && onClose()}>
      <DialogContent
        title={kind === "resolved" ? "Resolve this dispute?" : "Close without change?"}
        description={kind === "resolved" ? "The invoice goes back into your cash forecast. The customer sees your note." : "The invoice stands as issued. The customer sees your note."}
      >
        <form
          className="flex flex-col gap-4"
          onSubmit={async (e) => {
            e.preventDefault();
            if (!reason.trim()) return setError("Add a short note explaining the outcome.");
            setBusy(true);
            try {
              await onConfirm(reason.trim());
              toast.success(kind === "resolved" ? "Dispute resolved" : "Dispute closed");
              onClose();
            } catch (err) {
              toast.error(errorMessage(err));
            } finally {
              setBusy(false);
            }
          }}
        >
          <Field label="Note for the customer" error={error}>
            {(p) => <Textarea {...p} rows={3} value={reason} onChange={(e) => { setReason(e.target.value); setError(undefined); }} autoFocus />}
          </Field>
          <div className="flex justify-end gap-2">
            <Button variant="ghost" onClick={onClose}>Go back</Button>
            <Button type="submit" loading={busy}>{kind === "resolved" ? "Resolve dispute" : "Close dispute"}</Button>
          </div>
        </form>
      </DialogContent>
    </Dialog>
  );
}
