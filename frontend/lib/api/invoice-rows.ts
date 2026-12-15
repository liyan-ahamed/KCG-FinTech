"use client";

import { useMemo } from "react";

import { useCustomerNames, useSuppliers } from "./customers";
import { useInvoices, type InvoiceFilters } from "./invoices";
import { useRiskMap } from "./risk";
import type { InvoiceRow } from "@/components/invoices/invoice-table";

/** Invoices joined with the counterparty's name and the late-payment risk estimate. */
export function useInvoiceRows(filters: InvoiceFilters = {}) {
  const query = useInvoices(filters);
  const names = useCustomerNames();
  const suppliers = useSuppliers();
  const risk = useRiskMap();
  const rows = useMemo<InvoiceRow[]>(() => {
    const supplierNames = new Map((suppliers.data ?? []).map((s) => [s.id, s.name]));
    return (query.data ?? []).map((i) => ({
      ...i,
      party: (i.customer_id ? names.get(i.customer_id) : i.supplier_id ? supplierNames.get(i.supplier_id) : null) ?? "—",
      risk: risk.get(i.id) ?? null,
    }));
  }, [query.data, names, suppliers.data, risk]);
  return { ...query, rows };
}
