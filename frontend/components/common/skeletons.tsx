import { Skeleton } from "@/components/ui/skeleton";

export function SkeletonCard({ lines = 3, className = "" }: { lines?: number; className?: string }) {
  return (
    <div className={`rounded-card border border-border bg-surface p-5 ${className}`} aria-busy="true" aria-label="Loading">
      <Skeleton className="mb-4 h-4 w-1/3" />
      <Skeleton className="mb-3 h-8 w-1/2" />
      {Array.from({ length: lines }, (_, i) => (
        <Skeleton key={i} className="mb-2 h-3 w-full" />
      ))}
    </div>
  );
}

export function SkeletonTable({ rows = 6 }: { rows?: number }) {
  return (
    <div className="rounded-card border border-border bg-surface p-5" aria-busy="true" aria-label="Loading">
      <Skeleton className="mb-5 h-4 w-1/4" />
      {Array.from({ length: rows }, (_, i) => (
        <div key={i} className="flex items-center gap-4 border-t border-divider py-3.5">
          <Skeleton className="h-3 w-24" />
          <Skeleton className="h-3 flex-1" />
          <Skeleton className="h-3 w-20" />
          <Skeleton className="h-5 w-16 rounded-full" />
        </div>
      ))}
    </div>
  );
}

export function SkeletonChart({ height = 260 }: { height?: number }) {
  return (
    <div className="rounded-card border border-border bg-surface p-5" aria-busy="true" aria-label="Loading">
      <Skeleton className="mb-4 h-4 w-1/4" />
      <Skeleton className="w-full" />
      <div className="skeleton mt-2 w-full" style={{ height }} />
    </div>
  );
}
