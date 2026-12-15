"use client";

import { useMemo } from "react";

import { assessRisk, type RiskAssessment } from "@/lib/risk";

import { useInvoices } from "./invoices";
import { useLateness } from "./payments";
import type { Invoice } from "./types";

/** Late-payment risk for each open receivable, using the customer's whole ledger as context. */
export function useRiskMap(): Map<string, RiskAssessment | null> {
  const all = useInvoices();
  const late = useLateness(all.data);
  return useMemo(() => {
    const invoices = all.data ?? [];
    const totals = new Map<string, { outstanding_paise: number; overdue_paise: number }>();
    for (const invoice of invoices) {
      if (!invoice.customer_id || invoice.status !== "issued") continue;
      const t = totals.get(invoice.customer_id) ?? { outstanding_paise: 0, overdue_paise: 0 };
      t.outstanding_paise += invoice.outstanding_paise;
      if (invoice.is_overdue) t.overdue_paise += invoice.outstanding_paise;
      totals.set(invoice.customer_id, t);
    }
    const today = new Date();
    return new Map(
      invoices.map((invoice: Invoice) => {
        const customer = invoice.customer_id ? totals.get(invoice.customer_id) : undefined;
        const average = invoice.customer_id ? late.get(invoice.customer_id) : undefined;
        return [invoice.id, assessRisk(invoice, { ...customer, average_days_late: average ?? null }, today)];
      }),
    );
  }, [all.data, late]);
}
