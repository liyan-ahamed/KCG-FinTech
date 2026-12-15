"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, unwrap } from "./client";
import { cashFlowSchema, dashboardSchema, parseContract, simulationSchema } from "./contracts";
import { invalidateMoney } from "./invalidate";
import { orgKey, useOrg } from "./org";
import type { CashBalanceCreate, ObligationCreate, SimulationRequest } from "./types";

export const HORIZON = 90;

export function useDashboard() {
  const { orgId } = useOrg();
  return useQuery({
    queryKey: orgKey(orgId, "dashboard"),
    enabled: !!orgId,
    queryFn: async () => {
      const data = unwrap(
        await api.GET("/api/v1/organizations/{org_id}/finance/dashboard", {
          params: { path: { org_id: orgId }, query: { horizon_days: 30 } },
        }),
      );
      return parseContract(dashboardSchema, data, "dashboard");
    },
  });
}

/** Expected, conservative and optimistic projections for the next 90 days. */
export function useForecast(days = HORIZON) {
  const { orgId } = useOrg();
  return useQuery({
    queryKey: orgKey(orgId, "forecast", days),
    enabled: !!orgId,
    queryFn: async () => {
      const data = unwrap(
        await api.GET("/api/v1/organizations/{org_id}/finance/cash-flow", {
          params: { path: { org_id: orgId }, query: { horizon_days: days } },
        }),
      );
      return parseContract(cashFlowSchema, data, "forecast");
    },
  });
}

export function useCashBalances() {
  const { orgId } = useOrg();
  return useQuery({
    queryKey: orgKey(orgId, "forecast", "balances"),
    enabled: !!orgId,
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/organizations/{org_id}/finance/cash-balances", {
          params: { path: { org_id: orgId }, query: { kind: "bank", limit: 200 } },
        }),
      ).items,
  });
}

export function useRecordCashBalance() {
  const { orgId } = useOrg();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (body: CashBalanceCreate) =>
      unwrap(
        await api.POST("/api/v1/organizations/{org_id}/finance/cash-balances", {
          params: { path: { org_id: orgId } },
          body,
        }),
      ),
    onSuccess: () => invalidateMoney(queryClient, orgId),
  });
}

export function useSimulate() {
  const { orgId } = useOrg();
  return useMutation({
    mutationFn: async (body: SimulationRequest) => {
      const data = unwrap(
        await api.POST("/api/v1/organizations/{org_id}/finance/simulations", {
          params: { path: { org_id: orgId } },
          body,
        }),
      );
      return parseContract(simulationSchema, data, "simulation");
    },
  });
}

export function useObligations() {
  const { orgId } = useOrg();
  return useQuery({
    queryKey: orgKey(orgId, "payables", "obligations"),
    enabled: !!orgId,
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/organizations/{org_id}/finance/obligations", {
          params: { path: { org_id: orgId }, query: { status: ["planned"], limit: 200 } },
        }),
      ).items,
  });
}

export function useCreateObligation() {
  const { orgId } = useOrg();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (body: ObligationCreate) =>
      unwrap(
        await api.POST("/api/v1/organizations/{org_id}/finance/obligations", {
          params: { path: { org_id: orgId } },
          body,
        }),
      ),
    onSuccess: () => invalidateMoney(queryClient, orgId),
  });
}

export function useMarkObligationPaid() {
  const { orgId } = useOrg();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (id: string) =>
      unwrap(
        await api.POST("/api/v1/organizations/{org_id}/finance/obligations/{obligation_id}/mark-paid", {
          params: { path: { org_id: orgId, obligation_id: id } },
        }),
      ),
    onSuccess: () => invalidateMoney(queryClient, orgId),
  });
}
