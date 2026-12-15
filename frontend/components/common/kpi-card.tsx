import Link from "next/link";
import type { ReactNode } from "react";

import { formatINR, formatINRCompact } from "@/lib/format";

/** KPI tile with optional current-vs-overdue split bar. */
export function KpiCard({
  title,
  value,
  sub,
  split,
  href,
  compact,
}: {
  title: string;
  value: number;
  sub?: ReactNode;
  split?: { current: number; overdue: number };
  href?: string;
  compact?: boolean;
}) {
  const total = split ? split.current + split.overdue : 0;
  const overduePct = split && total > 0 ? Math.round((split.overdue / total) * 100) : 0;
  const body = (
    <>
      <p className="caps text-muted">{title}</p>
      <p className="tabular mt-2 text-[22px] font-bold text-green-950">{compact ? formatINRCompact(value) : formatINR(value)}</p>
      {sub ? <p className="mt-1 text-[13px] text-muted">{sub}</p> : null}
      {split ? (
        <div className="mt-4">
          <div className="flex h-2 overflow-hidden rounded-full bg-green-100" aria-hidden>
            <div className="h-full bg-green-500" style={{ width: `${100 - overduePct}%` }} />
            <div className="h-full bg-overdue" style={{ width: `${overduePct}%` }} />
          </div>
          <dl className="tabular mt-2 flex flex-wrap justify-between gap-x-3 text-xs">
            <div className="flex items-center gap-1.5">
              <span className="size-2 rounded-full bg-green-500" aria-hidden />
              <dt className="text-muted">Current</dt>
              <dd className="font-semibold">{compact ? formatINRCompact(split.current) : formatINR(split.current)}</dd>
            </div>
            <div className="flex items-center gap-1.5">
              <span className="size-2 rounded-full bg-overdue" aria-hidden />
              <dt className="text-muted">Overdue</dt>
              <dd className="font-semibold">{compact ? formatINRCompact(split.overdue) : formatINR(split.overdue)}</dd>
            </div>
          </dl>
        </div>
      ) : null}
    </>
  );
  const cls = "block h-full rounded-card border border-border bg-surface p-4 md:p-[22px]";
  return href ? (
    <Link href={href} className={`${cls} transition-colors hover:border-green-300`}>
      {body}
    </Link>
  ) : (
    <div className={cls}>{body}</div>
  );
}
