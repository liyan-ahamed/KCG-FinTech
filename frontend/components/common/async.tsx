"use client";

import { Loader2, RefreshCw } from "lucide-react";
import { useEffect, useState, type ReactNode } from "react";

import { Button } from "@/components/ui/button";
import { errorMessage } from "@/lib/api/errors";

type Phase = "wait" | "spinner" | "skeleton";

/** Loading rule (§5.7): nothing under 100ms, inline spinner up to 1s, skeleton beyond. */
export function useLoadPhase(loading: boolean): Phase {
  const [phase, setPhase] = useState<Phase>("wait");
  useEffect(() => {
    if (!loading) return;
    const spinner = setTimeout(() => setPhase("spinner"), 100);
    const skeleton = setTimeout(() => setPhase("skeleton"), 1000);
    return () => {
      clearTimeout(spinner);
      clearTimeout(skeleton);
      setPhase("wait");
    };
  }, [loading]);
  return phase;
}

interface QueryLike {
  isLoading: boolean;
  error: unknown;
  refetch: () => unknown;
}

/** Renders loading, error (with retry) and content states in the same reserved space. */
export function Async({
  query,
  skeleton,
  minHeight = 120,
  children,
}: {
  query: QueryLike;
  skeleton: ReactNode;
  minHeight?: number;
  children: () => ReactNode;
}) {
  const phase = useLoadPhase(query.isLoading);
  if (query.isLoading) {
    if (phase === "skeleton") return <>{skeleton}</>;
    return (
      <div style={{ minHeight }} className="flex items-center justify-center" aria-busy="true">
        {phase === "spinner" ? <Loader2 className="size-5 animate-spin text-green-700" aria-label="Loading" /> : null}
      </div>
    );
  }
  if (query.error) return <ErrorState error={query.error} onRetry={() => query.refetch()} />;
  return <>{children()}</>;
}

export function ErrorState({ error, onRetry, title = "We couldn't load this" }: { error: unknown; onRetry?: () => void; title?: string }) {
  return (
    <div role="alert" className="flex flex-col items-start gap-3 rounded-card border border-border bg-surface p-5">
      <div>
        <p className="font-semibold text-green-950">{title}</p>
        <p className="mt-1 text-sm text-muted">{errorMessage(error)}</p>
      </div>
      {onRetry ? (
        <Button variant="secondary" size="sm" onClick={onRetry}>
          <RefreshCw /> Try again
        </Button>
      ) : null}
    </div>
  );
}
