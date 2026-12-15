"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useMemo } from "react";

import { api, unwrap } from "./client";
import { orgKey, useOrg } from "./org";
import type { CustomerCreate } from "./types";

export function useCustomers() {
  const { orgId } = useOrg();
  return useQuery({
    queryKey: orgKey(orgId, "customers"),
    enabled: !!orgId,
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/organizations/{org_id}/customers", {
          params: { path: { org_id: orgId }, query: { limit: 200 } },
        }),
      ).items,
  });
}

export function useCustomerNames(): Map<string, string> {
  const { data } = useCustomers();
  return useMemo(() => new Map((data ?? []).map((c) => [c.id, c.name])), [data]);
}

export function useCustomer(id: string) {
  const { orgId } = useOrg();
  return useQuery({
    queryKey: orgKey(orgId, "customer", id),
    enabled: !!orgId && !!id,
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/organizations/{org_id}/customers/{party_id}", {
          params: { path: { org_id: orgId, party_id: id } },
        }),
      ),
  });
}

export function useCreateCustomer() {
  const { orgId } = useOrg();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (body: CustomerCreate) =>
      unwrap(await api.POST("/api/v1/organizations/{org_id}/customers", { params: { path: { org_id: orgId } }, body })),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: orgKey(orgId, "customers") }),
  });
}

export function useSuppliers() {
  const { orgId } = useOrg();
  return useQuery({
    queryKey: orgKey(orgId, "suppliers"),
    enabled: !!orgId,
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/organizations/{org_id}/suppliers", {
          params: { path: { org_id: orgId }, query: { limit: 200 } },
        }),
      ).items,
  });
}

export function useCreateSupplier() {
  const { orgId } = useOrg();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (body: CustomerCreate) =>
      unwrap(await api.POST("/api/v1/organizations/{org_id}/suppliers", { params: { path: { org_id: orgId } }, body })),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: orgKey(orgId, "suppliers") }),
  });
}
