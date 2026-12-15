"use client";

import { AlertCircle, ArrowRight, CircleCheck } from "lucide-react";
import Link from "next/link";
import { useState } from "react";

import { ReviewSheet } from "@/components/payments/review-sheet";
import { Button } from "@/components/ui/button";
import { Card, CardHeader } from "@/components/ui/card";
import type { ActionItem } from "@/lib/api/contracts";
import { useReviewQueue } from "@/lib/api/reconciliation";
import { formatINR } from "@/lib/format";

const DOT: Record<ActionItem["priority"], string> = {
  urgent: "bg-danger-dot",
  high: "bg-danger-dot",
  medium: "bg-overdue",
  low: "bg-green-500",
};

/** Map a backend action item to the one button that resolves it (§5.1: every alert has an action). */
function actionFor(item: ActionItem): { label: string; href?: string; review?: boolean } {
  const link = (item.link ?? {}) as Record<string, string>;
  switch (item.type) {
    case "cash_shortage":
      return { label: "Plan for it", href: "/simulator" };
    case "record_bank_balance":
    case "stale_bank_balance":
      return { label: "Update balance", href: "/forecast#balance" };
    case "follow_up_overdue":
    case "missed_instalment":
      return { label: "Send reminder", href: `/invoices/${link.invoice_id}?remind=1` };
    case "resolve_dispute":
      return { label: "Open dispute", href: `/disputes/${link.dispute_id}` };
    case "reconcile_bank":
      return { label: "Review", review: true };
    default:
      return { label: "Open", href: link.invoice_id ? `/invoices/${link.invoice_id}` : "/" };
  }
}

export function AttentionList({ items }: { items: ActionItem[] }) {
  const queue = useReviewQueue();
  const [reviewing, setReviewing] = useState<string | null>(null);
  const rows = items.slice(0, 6);
  return (
    <Card className="h-full">
      <CardHeader title="Needs your attention" sub={items.length ? `${items.length} to look at` : undefined} />
      {rows.length === 0 ? (
        <p className="flex items-center gap-2 text-sm text-muted">
          <CircleCheck className="size-4 text-green-600" aria-hidden /> Nothing needs you right now.
        </p>
      ) : (
        <ul className="divide-y divide-divider">
          {rows.map((item) => {
            const action = actionFor(item);
            const firstReview = queue.data?.[0]?.id ?? null;
            return (
              <li key={`${item.type}-${item.title}`} className="flex items-center gap-3 py-3 first:pt-0 last:pb-0">
                <span className={`size-2 shrink-0 rounded-full ${DOT[item.priority]}`} aria-hidden />
                <div className="min-w-0 flex-1">
                  <p className="line-clamp-2 text-sm font-semibold text-green-950 md:truncate">
                    <span className="sr-only">{item.priority} priority: </span>
                    {item.title}
                  </p>
                  <p className="truncate text-[13px] text-muted">
                    {item.amount_paise != null ? `${formatINR(item.amount_paise)} · ` : ""}
                    {item.detail}
                  </p>
                </div>
                {action.review ? (
                  firstReview ? (
                    <Button size="sm" variant="soft" onClick={() => setReviewing(firstReview)}>
                      Review
                    </Button>
                  ) : (
                    <Button size="sm" variant="soft" asChild>
                      <Link href="/payments">Review</Link>
                    </Button>
                  )
                ) : (
                  <Button size="sm" variant="soft" asChild>
                    <Link href={action.href ?? "/"}>{action.label}</Link>
                  </Button>
                )}
              </li>
            );
          })}
        </ul>
      )}
      {items.length > rows.length ? (
        <Link href="/invoices?filter=overdue" className="mt-3 inline-flex min-h-11 items-center gap-1 text-sm font-semibold text-green-700">
          See all <ArrowRight className="size-4" aria-hidden />
        </Link>
      ) : null}
      <ReviewSheet transactionId={reviewing} open={!!reviewing} onOpenChange={(o) => !o && setReviewing(null)} />
    </Card>
  );
}

export function WarningList({ warnings }: { warnings: string[] }) {
  if (!warnings.length) return null;
  return (
    <ul className="flex flex-col gap-2">
      {warnings.slice(0, 2).map((w) => (
        <li key={w} className="flex gap-2 rounded-control bg-warn-bg px-3 py-2 text-[13px] text-warn-fg">
          <AlertCircle className="mt-0.5 size-4 shrink-0" aria-hidden /> {w}
        </li>
      ))}
    </ul>
  );
}
