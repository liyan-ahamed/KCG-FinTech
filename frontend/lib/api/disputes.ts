"use client";

import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api, unwrap } from "./client";
import { invalidateMoney } from "./invalidate";
import { orgKey, useOrg } from "./org";

export function useDisputes() {
  const { orgId } = useOrg();
  return useQuery({
    queryKey: orgKey(orgId, "disputes"),
    enabled: !!orgId,
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/organizations/{org_id}/disputes", {
          params: { path: { org_id: orgId }, query: { limit: 200 } },
        }),
      ).items,
  });
}

export function useDispute(id: string) {
  const { orgId } = useOrg();
  return useQuery({
    queryKey: orgKey(orgId, "disputes", id),
    enabled: !!orgId && !!id,
    queryFn: async () =>
      unwrap(
        await api.GET("/api/v1/organizations/{org_id}/disputes/{dispute_id}", {
          params: { path: { org_id: orgId, dispute_id: id } },
        }),
      ),
  });
}

type DisputeAction =
  | { kind: "message"; body: string }
  | { kind: "request_info"; body: string }
  | { kind: "review" }
  | { kind: "resolve"; resolution: "resolved" | "rejected"; reason: string };

export function useDisputeAction(id: string) {
  const { orgId } = useOrg();
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: async (action: DisputeAction) => {
      const path = { org_id: orgId, dispute_id: id };
      switch (action.kind) {
        case "message":
          return unwrap(
            await api.POST("/api/v1/organizations/{org_id}/disputes/{dispute_id}/messages", {
              params: { path },
              body: { body: action.body },
            }),
          );
        case "request_info":
          return unwrap(
            await api.POST("/api/v1/organizations/{org_id}/disputes/{dispute_id}/request-information", {
              params: { path },
              body: { body: action.body },
            }),
          );
        case "review":
          return unwrap(await api.POST("/api/v1/organizations/{org_id}/disputes/{dispute_id}/review", { params: { path } }));
        case "resolve":
          return unwrap(
            await api.POST("/api/v1/organizations/{org_id}/disputes/{dispute_id}/resolve", {
              params: { path },
              body: { resolution: action.resolution, reason: action.reason },
            }),
          );
      }
    },
    onSuccess: async () => {
      await queryClient.invalidateQueries({ queryKey: orgKey(orgId, "disputes") });
      await invalidateMoney(queryClient, orgId);
    },
  });
}
