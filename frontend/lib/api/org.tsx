"use client";

import { useQuery, useQueryClient } from "@tanstack/react-query";
import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";

import type { Role } from "@/lib/auth";

import { api, unwrap } from "./client";
import type { Organization } from "./types";

const STORAGE_KEY = "cb.org";

interface OrgState {
  orgs: Organization[];
  org: Organization | null;
  orgId: string;
  role: Role | null;
  isLoading: boolean;
  error: unknown;
  switchOrg: (id: string) => void;
}

const OrgContext = createContext<OrgState | null>(null);

export function OrgProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const query = useQuery({
    queryKey: ["organizations"],
    queryFn: async () => unwrap(await api.GET("/api/v1/organizations")).items,
  });
  // Rendered only after the client session gate, so localStorage is available here.
  const [selected, setSelected] = useState<string | null>(() =>
    typeof window === "undefined" ? null : window.localStorage.getItem(STORAGE_KEY),
  );
  const orgs = useMemo(() => query.data ?? [], [query.data]);
  const org = orgs.find((o) => o.id === selected) ?? orgs[0] ?? null;
  const switchOrg = useCallback(
    (id: string) => {
      window.localStorage.setItem(STORAGE_KEY, id);
      setSelected(id);
      queryClient.removeQueries({ predicate: (q) => q.queryKey[0] === "org" });
    },
    [queryClient],
  );
  const value: OrgState = {
    orgs,
    org,
    orgId: org?.id ?? "",
    role: (org?.role as Role | null | undefined) ?? null,
    isLoading: query.isLoading,
    error: query.error,
    switchOrg,
  };
  return <OrgContext.Provider value={value}>{children}</OrgContext.Provider>;
}

export function useOrg(): OrgState {
  const value = useContext(OrgContext);
  if (!value) throw new Error("useOrg must be used inside OrgProvider");
  return value;
}

/** Query keys are scoped by organization: ["org", orgId, domain, ...]. */
export function orgKey(orgId: string, ...parts: unknown[]) {
  return ["org", orgId, ...parts] as const;
}
