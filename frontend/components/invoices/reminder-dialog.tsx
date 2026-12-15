"use client";

import { Copy, Mail, MessageCircle } from "lucide-react";
import { useEffect, useState } from "react";

import { Button } from "@/components/ui/button";
import { Dialog, DialogContent } from "@/components/ui/dialog";
import { Field, Textarea } from "@/components/ui/field";
import { errorMessage } from "@/lib/api/errors";
import { useCreatePortalLink } from "@/lib/api/invoices";
import type { InvoiceDetail } from "@/lib/api/types";
import { daysBetween, formatDate, formatINR } from "@/lib/format";

import { copy, whatsappUrl } from "./pay-link-card";

export type ReminderKind = "reminder" | "msme";

function draft(kind: ReminderKind, invoice: InvoiceDetail, customer: string, business: string, url: string) {
  const amount = formatINR(invoice.outstanding_paise);
  if (kind === "msme") {
    const age = invoice.issue_date ? daysBetween(invoice.issue_date, new Date()) : 45;
    return [
      `Dear ${customer},`,
      ``,
      `This is a formal notice regarding invoice ${invoice.number} dated ${formatDate(invoice.issue_date)} for ${formatINR(invoice.total_paise)}, of which ${amount} remains unpaid after ${age} days.`,
      ``,
      `Under Section 15 of the MSMED Act, 2006, payment to a registered micro or small enterprise is due within 45 days of acceptance. Under Section 16, delayed amounts attract compound interest at three times the bank rate notified by the RBI.`,
      ``,
      `Please clear the balance at: ${url}`,
      ``,
      `Regards,`,
      business,
    ].join("\n");
  }
  const due = invoice.due_date ? (invoice.is_overdue ? `was due on ${formatDate(invoice.due_date)}` : `is due on ${formatDate(invoice.due_date)}`) : "is open";
  return `Hi ${customer}, a friendly reminder that invoice ${invoice.number} for ${amount} ${due}. You can view and pay it here: ${url}\n\nThank you,\n${business}`;
}

/** Reminders are sent from the owner's own WhatsApp or email, with a customer portal link. */
export function ReminderDialog({
  kind,
  open,
  onOpenChange,
  invoice,
  customer,
  business,
}: {
  kind: ReminderKind;
  open: boolean;
  onOpenChange: (open: boolean) => void;
  invoice: InvoiceDetail;
  customer: { name: string; phone?: string | null; email?: string | null } | null;
  business: string;
}) {
  const portal = useCreatePortalLink();
  const [text, setText] = useState("");
  const { mutate, reset } = portal;

  useEffect(() => {
    if (!open) return;
    reset();
    mutate(invoice.id, {
      onSuccess: (token) => setText(draft(kind, invoice, customer?.name ?? "there", business, token.url)),
    });
    // Generate one portal link per opening.
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, kind, invoice.id]);

  const title = kind === "msme" ? "Send 45-day payment notice" : "Send reminder";
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        title={title}
        description={
          kind === "msme"
            ? "Use this only if your business is Udyam-registered as a micro or small enterprise."
            : "Edit the message, then send it from your WhatsApp or email."
        }
      >
        {portal.isError ? (
          <div role="alert" className="flex flex-col items-start gap-3">
            <p className="text-sm text-danger-fg">{errorMessage(portal.error)}</p>
            <Button variant="secondary" onClick={() => mutate(invoice.id, { onSuccess: (t) => setText(draft(kind, invoice, customer?.name ?? "there", business, t.url)) })}>
              Try again
            </Button>
          </div>
        ) : (
          <div className="flex flex-col gap-4">
            <Field label="Message" hint="Includes a secure link where the customer can view, pay or raise a query.">
              {(p) => <Textarea {...p} rows={kind === "msme" ? 12 : 6} value={portal.isPending ? "Preparing a secure link…" : text} onChange={(e) => setText(e.target.value)} disabled={portal.isPending} />}
            </Field>
            <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
              <Button asChild disabled={portal.isPending}>
                <a href={whatsappUrl(customer?.phone, text)} target="_blank" rel="noreferrer">
                  <MessageCircle /> WhatsApp
                </a>
              </Button>
              <Button variant="secondary" asChild>
                <a href={`mailto:${customer?.email ?? ""}?subject=${encodeURIComponent(`${title}: ${invoice.number}`)}&body=${encodeURIComponent(text)}`}>
                  <Mail /> Email
                </a>
              </Button>
              <Button variant="secondary" onClick={() => copy(text, "Message")} disabled={portal.isPending}>
                <Copy /> Copy message
              </Button>
            </div>
            {!customer?.phone ? <p className="text-xs text-muted">No mobile number saved for this customer — WhatsApp will ask you to pick a chat.</p> : null}
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}
