"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, unwrap } from "./client";
import { invalidateMoney } from "./invalidate";
import { orgKey, useOrg } from "./org";
import type { InvoiceCreate } from "./types";

export interface InvoiceFilters {
  kind?: "receivable" | "payable";
  q?: string;
  overdue?: boolean;
  payment_status?: "unpaid" | "partially_paid" | "paid";
  customer_id?: string;
  supplier_id?: string;
}

export function useInvoices(filters: InvoiceFilters = {}) {
  const { orgId } = useOrg();
  const query = { kind: "receivable" as const, ...filters, limit: 200 };
  return useQuery({
    queryKey: orgKey(orgId, "invoices", query),
    enabled: !!orgId,
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/organizations/{org_id}/invoices", { params: { path: { org_id: orgId }, query } }),
      ).items,
  });
}

/** Polls every 5s while a payment can still arrive (spec: stop once paid). */
export function useInvoice(id: string, opts: { poll?: boolean } = {}) {
  const { orgId } = useOrg();
  return useQuery({
    queryKey: orgKey(orgId, "invoice", id),
    enabled: !!orgId && !!id,
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/organizations/{org_id}/invoices/{invoice_id}", {
          params: { path: { org_id: orgId, invoice_id: id } },
        }),
      ),
    refetchInterval: (q) =>
      opts.poll && q.state.data?.status === "issued" && q.state.data.payment_status !== "paid" ? 5000 : false,
  });
}

export function useInvoicePayments(id: string, opts: { poll?: boolean } = {}) {
  const { orgId } = useOrg();
  return useQuery({
    queryKey: orgKey(orgId, "invoice", id, "payments"),
    enabled: !!orgId && !!id,
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/organizations/{org_id}/invoices/{invoice_id}/payments", {
          params: { path: { org_id: orgId, invoice_id: id } },
        }),
      ),
    refetchInterval: opts.poll ? 5000 : false,
  });
}

export function usePaymentLinks(id: string) {
  const { orgId } = useOrg();
  return useQuery({
    queryKey: orgKey(orgId, "invoice", id, "links"),
    enabled: !!orgId && !!id,
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/organizations/{org_id}/invoices/{invoice_id}/payment-links", {
          params: { path: { org_id: orgId, invoice_id: id } },
        }),
      ),
  });
}

function useInvoiceMutation<TVars, TResult>(fn: (orgId: string, vars: TVars) => Promise<TResult>) {
  const { orgId } = useOrg();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: (vars: TVars) => fn(orgId, vars),
    onSuccess: () => invalidateMoney(queryClient, orgId),
  });
}

export function useCreateInvoice() {
  return useInvoiceMutation(async (orgId, body: InvoiceCreate) =>
    unwrap(await api.POST("/api/v1/organizations/{org_id}/invoices", { params: { path: { org_id: orgId } }, body })),
  );
}

export function useIssueInvoice() {
  return useInvoiceMutation(async (orgId, id: string) =>
    unwrap(
      await api.POST("/api/v1/organizations/{org_id}/invoices/{invoice_id}/issue", {
        params: { path: { org_id: orgId, invoice_id: id } },
      }),
    ),
  );
}

export function useVoidInvoice() {
  return useInvoiceMutation(async (orgId, vars: { id: string; reason: string }) =>
    unwrap(
      await api.POST("/api/v1/organizations/{org_id}/invoices/{invoice_id}/void", {
        params: { path: { org_id: orgId, invoice_id: vars.id } },
        body: { reason: vars.reason },
      }),
    ),
  );
}

export function useCreatePaymentLink() {
  return useInvoiceMutation(async (orgId, vars: { id: string; accept_partial: boolean }) =>
    unwrap(
      await api.POST("/api/v1/organizations/{org_id}/invoices/{invoice_id}/payment-link", {
        params: { path: { org_id: orgId, invoice_id: vars.id } },
        body: { accept_partial: vars.accept_partial },
      }),
    ),
  );
}

/** A customer portal link for reminders (the customer pays from the portal). */
export function useCreatePortalLink() {
  const { orgId } = useOrg();
  return useMutation({
    mutationFn: async (invoiceId: string) =>
      unwrap(
        await api.POST("/api/v1/organizations/{org_id}/invoices/{invoice_id}/portal-tokens", {
          params: { path: { org_id: orgId, invoice_id: invoiceId } },
          body: {},
        }),
      ),
  });
}
