"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, unwrap } from "./client";
import { invalidateMoney } from "./invalidate";
import { orgKey, useOrg } from "./org";

/** Bank credits that still need a human decision (the "unusual payment" review queue). */
export function useReviewQueue() {
  const { orgId } = useOrg();
  return useQuery({
    queryKey: orgKey(orgId, "payments", "review-queue"),
    enabled: !!orgId,
    queryFn: async () => {
      const data = unwrap(
        await api.GET("/api/v1/organizations/{org_id}/bank-transactions", {
          params: { path: { org_id: orgId }, query: { needs_review: true, limit: 50 } },
        }),
      );
      return (data.items ?? []) as import("./types").BankTransaction[];
    },
  });
}

export function useTransactionDetail(id: string | null) {
  const { orgId } = useOrg();
  return useQuery({
    queryKey: orgKey(orgId, "payments", "bank-transaction", id),
    enabled: !!orgId && !!id,
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/organizations/{org_id}/bank-transactions/{transaction_id}", {
          params: { path: { org_id: orgId, transaction_id: id as string } },
        }),
      ),
  });
}

export function useEngineStatus() {
  const { orgId } = useOrg();
  return useQuery({
    queryKey: orgKey(orgId, "engine-status"),
    enabled: !!orgId,
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/organizations/{org_id}/reconciliation/engine-status", {
          params: { path: { org_id: orgId } },
        }),
      ) as Record<string, { configured?: boolean; available?: boolean; model_version?: string | null; version?: string | null; reason?: string | null; calibration_verified?: boolean; fallback_engine?: string }>,
  });
}

type ReviewAction =
  | { kind: "recommend" }
  | {
      kind: "approve";
      recommendation_id: string;
      allocations: { invoice_id: string; amount_paise: number }[];
      acknowledge_ambiguity: boolean;
    }
  | { kind: "reject"; recommendation_id: string; reason: string }
  | { kind: "no_match"; reason: string };

/** Human-in-the-loop decisions on a bank credit. Recommendations never post money by themselves. */
export function useReviewAction(transactionId: string) {
  const { orgId } = useOrg();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (action: ReviewAction) => {
      const path = { org_id: orgId, transaction_id: transactionId };
      switch (action.kind) {
        case "recommend":
          return unwrap(
            await api.POST("/api/v1/organizations/{org_id}/bank-transactions/{transaction_id}/recommendations", {
              params: { path },
            }),
          );
        case "approve":
          return unwrap(
            await api.POST("/api/v1/organizations/{org_id}/bank-transactions/{transaction_id}/confirm", {
              params: { path },
              body: {
                recommendation_id: action.recommendation_id,
                allocations: action.allocations,
                acknowledge_ambiguity: action.acknowledge_ambiguity,
              },
            }),
          );
        case "reject":
          return unwrap(
            await api.POST("/api/v1/organizations/{org_id}/bank-transactions/{transaction_id}/reject-recommendation", {
              params: { path },
              body: { recommendation_id: action.recommendation_id, reason: action.reason },
            }),
          );
        case "no_match":
          return unwrap(
            await api.POST("/api/v1/organizations/{org_id}/bank-transactions/{transaction_id}/no-match", {
              params: { path },
              body: { reason: action.reason },
            }),
          );
      }
    },
    onSuccess: () => invalidateMoney(queryClient, orgId),
  });
}
