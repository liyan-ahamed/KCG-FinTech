"use client";

import { useQuery } from "@tanstack/react-query";
import { useMemo } from "react";

import { averageDaysLate } from "@/lib/risk";

import { api, unwrap } from "./client";
import { orgKey, useOrg } from "./org";
import type { Invoice, Payment } from "./types";

export function usePayments() {
  const { orgId } = useOrg();
  return useQuery({
    queryKey: orgKey(orgId, "payments"),
    enabled: !!orgId,
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/organizations/{org_id}/payments", {
          params: { path: { org_id: orgId }, query: { limit: 200 } },
        }),
      ).items,
  });
}

/** Per customer: average days paid after the due date, from verified payments. */
export function lateness(invoices: Invoice[], payments: Payment[]): Map<string, number | null> {
  const paidAt = new Map<string, string>();
  for (const payment of payments) {
    if (payment.status !== "confirmed" || !payment.captured_at) continue;
    for (const allocation of payment.allocations) {
      if (allocation.status !== "active") continue;
      const previous = paidAt.get(allocation.invoice_id);
      if (!previous || previous < payment.captured_at) paidAt.set(allocation.invoice_id, payment.captured_at);
    }
  }
  const rows = new Map<string, { due_date: string | null; paid_at: string | null }[]>();
  for (const invoice of invoices) {
    if (!invoice.customer_id || invoice.payment_status !== "paid") continue;
    const list = rows.get(invoice.customer_id) ?? [];
    list.push({ due_date: invoice.due_date, paid_at: paidAt.get(invoice.id) ?? null });
    rows.set(invoice.customer_id, list);
  }
  return new Map([...rows].map(([id, list]) => [id, averageDaysLate(list)]));
}

export function useLateness(invoices: Invoice[] | undefined) {
  const payments = usePayments();
  return useMemo(() => lateness(invoices ?? [], payments.data ?? []), [invoices, payments.data]);
}
