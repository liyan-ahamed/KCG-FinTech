"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, unwrap } from "./client";
import { orgKey, useOrg } from "./org";

export function useNotifications() {
  const { orgId } = useOrg();
  return useQuery({
    queryKey: orgKey(orgId, "notifications"),
    enabled: !!orgId,
    refetchInterval: 60_000,
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/organizations/{org_id}/notifications", {
          params: { path: { org_id: orgId }, query: { limit: 30 } },
        }),
      ).items,
  });
}

export function useMarkNotificationRead() {
  const { orgId } = useOrg();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (id: string) =>
      unwrap(
        await api.POST("/api/v1/organizations/{org_id}/notifications/{notification_id}/read", {
          params: { path: { org_id: orgId, notification_id: id } },
        }),
      ),
    onSuccess: () => queryClient.invalidateQueries({ queryKey: orgKey(orgId, "notifications") }),
  });
}
