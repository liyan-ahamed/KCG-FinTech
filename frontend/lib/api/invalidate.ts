import type { QueryClient } from "@tanstack/react-query";

/** After anything that moves money or changes an invoice, refresh every view derived from it. */
export function invalidateMoney(queryClient: QueryClient, orgId: string) {
  const domains = new Set(["dashboard", "invoices", "invoice", "forecast", "payments", "customers", "customer", "payables", "notifications"]);
  return queryClient.invalidateQueries({
    predicate: (q) => q.queryKey[0] === "org" && q.queryKey[1] === orgId && domains.has(String(q.queryKey[2])),
  });
}
