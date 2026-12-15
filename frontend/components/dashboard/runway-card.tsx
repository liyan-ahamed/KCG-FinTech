import { CalendarClock } from "lucide-react";
import Link from "next/link";

import { formatDate, formatINR } from "@/lib/format";

/** The one number that matters: days of cash left (dark card, 44px KPI). */
export function RunwayCard({
  days,
  beyond,
  percent,
  horizon,
  nextSqueeze,
  unverified,
}: {
  days: number;
  beyond: boolean;
  percent: number;
  horizon: number;
  nextSqueeze: { date: string; reason: string; amount: number } | null;
  unverified?: boolean;
}) {
  const tone = beyond || days >= 30 ? "bg-green-300" : days >= 14 ? "bg-overdue" : "bg-danger-dot";
  return (
    <Link href="/forecast" className="on-dark block h-full rounded-card bg-green-900 p-5 text-white transition-colors hover:bg-green-800 md:p-[22px]">
      <p className="caps text-green-300">Days of cash left</p>
      <p className="tabular mt-1 flex items-baseline gap-2">
        <span className="text-[44px] font-bold leading-none">{beyond ? `${horizon}+` : days}</span>
        <span className="text-sm text-green-100">days</span>
      </p>
      <div
        className="mt-4 h-2 overflow-hidden rounded-full bg-green-800"
        role="meter"
        aria-valuemin={0}
        aria-valuemax={horizon}
        aria-valuenow={Math.min(days, horizon)}
        aria-label={`${beyond ? `More than ${horizon}` : days} days of cash`}
      >
        <div className={`h-full rounded-full ${tone}`} style={{ width: `${Math.max(4, percent)}%` }} />
      </div>
      {nextSqueeze ? (
        <p className="mt-4 flex items-start gap-2 text-[13px] text-green-100">
          <CalendarClock className="mt-0.5 size-4 shrink-0 text-green-300" aria-hidden />
          <span>
            Next squeeze <strong className="text-white">{formatDate(nextSqueeze.date, "d MMM")}</strong>: {nextSqueeze.reason} ({formatINR(nextSqueeze.amount)})
          </span>
        </p>
      ) : (
        <p className="mt-4 text-[13px] text-green-100">No cash squeeze in the next {horizon} days on the expected forecast.</p>
      )}
      {unverified ? <p className="mt-2 text-xs text-green-300">Starts from ₹0 until you record a verified bank balance.</p> : null}
    </Link>
  );
}
