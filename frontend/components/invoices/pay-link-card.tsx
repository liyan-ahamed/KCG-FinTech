"use client";

import { Copy, ExternalLink, Link2, MessageCircle, Smartphone } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { Button } from "@/components/ui/button";
import { Card, CardHeader } from "@/components/ui/card";
import { Chip } from "@/components/ui/chip";
import { Switch } from "@/components/ui/switch";
import { errorMessage } from "@/lib/api/errors";
import { useCreatePaymentLink } from "@/lib/api/invoices";
import type { InvoiceDetail, PaymentLink } from "@/lib/api/types";
import { getMode } from "@/lib/auth";
import { formatDate, formatINR } from "@/lib/format";
import { simulateDemoPayment } from "@/lib/mocks/demo";
import { useQueryClient } from "@tanstack/react-query";

export function whatsappUrl(phone: string | null | undefined, text: string) {
  const digits = (phone ?? "").replace(/\D/g, "");
  const number = digits.length === 10 ? `91${digits}` : digits;
  return `https://wa.me/${number}?text=${encodeURIComponent(text)}`;
}

export async function copy(text: string, what = "Link") {
  try {
    await navigator.clipboard.writeText(text);
    toast.success(`${what} copied`);
  } catch {
    toast.error("Couldn't copy automatically. Select the text and copy it instead.");
  }
}

const LINK_LABEL: Record<PaymentLink["status"], string> = {
  created: "Active",
  partially_paid: "Part paid",
  paid: "Paid",
  cancel_pending: "Cancelling",
  cancelled: "Cancelled",
  expired: "Expired",
};

/** Razorpay Test Mode payment link: create, copy, open and share on WhatsApp. */
export function PayLinkCard({ invoice, links, customer }: { invoice: InvoiceDetail; links: PaymentLink[]; customer: { name: string; phone?: string | null } | null }) {
  const create = useCreatePaymentLink();
  const queryClient = useQueryClient();
  const [partial, setPartial] = useState(true);
  const [paying, setPaying] = useState(false);
  const active = links.find((l) => l.status === "created" || l.status === "partially_paid");
  const demo = getMode() === "demo";
  const message = active
    ? `Hi ${customer?.name ?? ""}, here is the payment link for invoice ${invoice.number} (${formatINR(invoice.outstanding_paise)}): ${active.url}`
    : "";

  if (invoice.status !== "issued" || invoice.payment_status === "paid") return null;

  return (
    <Card>
      <CardHeader title="Payment link" sub="Razorpay Test Mode — no real money moves" action={active ? <Chip tone="green">{LINK_LABEL[active.status]}</Chip> : null} />
      {active ? (
        <div className="flex flex-col gap-3">
          <div className="flex items-center gap-2 rounded-control bg-green-50 px-3 py-2.5">
            <Link2 className="size-4 shrink-0 text-green-700" aria-hidden />
            <span className="min-w-0 flex-1 truncate text-sm" title={active.url}>
              {active.url}
            </span>
          </div>
          <p className="text-[13px] text-muted">
            {active.accept_partial ? "Part payments allowed" : "Full amount only"} · created {formatDate(active.created_at, "d MMM")}
            {active.expire_by ? ` · expires ${formatDate(active.expire_by, "d MMM")}` : ""}
          </p>
          <div className="grid grid-cols-1 gap-2 sm:grid-cols-3">
            <Button variant="secondary" onClick={() => copy(active.url)}>
              <Copy /> Copy link
            </Button>
            <Button variant="secondary" asChild>
              <a href={active.url} target="_blank" rel="noreferrer">
                <ExternalLink /> Open link
              </a>
            </Button>
            <Button variant="secondary" asChild>
              <a href={whatsappUrl(customer?.phone, message)} target="_blank" rel="noreferrer">
                <MessageCircle /> WhatsApp
              </a>
            </Button>
          </div>
          {demo ? (
            <div className="rounded-control border border-dashed border-green-300 p-3">
              <p className="text-[13px] text-muted">Demo: see what happens when the customer pays.</p>
              <div className="mt-2 flex flex-wrap gap-2">
                <Button
                  size="sm"
                  loading={paying}
                  onClick={async () => {
                    setPaying(true);
                    try {
                      const amount = active.accept_partial ? Math.min(invoice.outstanding_paise, Math.round(invoice.total_paise / 2)) : invoice.outstanding_paise;
                      await simulateDemoPayment(invoice.id, amount);
                      await queryClient.invalidateQueries();
                    } catch (error) {
                      toast.error(errorMessage(error));
                    } finally {
                      setPaying(false);
                    }
                  }}
                >
                  <Smartphone /> Simulate customer payment
                </Button>
              </div>
            </div>
          ) : null}
        </div>
      ) : (
        <div className="flex flex-col gap-4">
          <p className="text-sm text-muted">Create a link your customer can pay by UPI, card or netbanking.</p>
          <div className="flex items-start justify-between gap-4">
            <label htmlFor="link-partial" className="text-sm">
              <span className="block font-semibold text-green-950">Allow part payments</span>
              <span className="text-muted">They can pay some now and the rest later.</span>
            </label>
            <Switch id="link-partial" checked={partial} onCheckedChange={setPartial} />
          </div>
          <Button
            loading={create.isPending}
            onClick={async () => {
              try {
                await create.mutateAsync({ id: invoice.id, accept_partial: partial });
                toast.success("Payment link created");
              } catch (error) {
                toast.error(errorMessage(error));
              }
            }}
          >
            <Link2 /> Create payment link
          </Button>
        </div>
      )}
    </Card>
  );
}
