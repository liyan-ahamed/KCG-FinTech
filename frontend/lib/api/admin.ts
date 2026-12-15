"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, unwrap } from "./client";
import { orgKey, useOrg } from "./org";

export function useMe() {
  return useQuery({
    queryKey: ["me"],
    staleTime: 5 * 60_000,
    queryFn: async () => unwrap(await api.GET("/api/v1/auth/me")),
  });
}

export function useAuditLogs() {
  const { orgId } = useOrg();
  return useQuery({
    queryKey: orgKey(orgId, "audit"),
    enabled: !!orgId,
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/organizations/{org_id}/audit-logs", {
          params: { path: { org_id: orgId }, query: { limit: 100 } },
        }),
      ).items,
  });
}

export function useMemberships() {
  const { orgId } = useOrg();
  return useQuery({
    queryKey: orgKey(orgId, "memberships"),
    enabled: !!orgId,
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/organizations/{org_id}/memberships", {
          params: { path: { org_id: orgId } },
        }),
      ).items,
  });
}

export function useCreateOrganization() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (body: { name: string; slug: string }) =>
      unwrap(await api.POST("/api/v1/organizations", { body })),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: ["organizations"] }),
  });
}

export async function registerUser(body: { email: string; full_name: string; password: string }) {
  return unwrap(await api.POST("/api/v1/auth/register", { body }));
}
