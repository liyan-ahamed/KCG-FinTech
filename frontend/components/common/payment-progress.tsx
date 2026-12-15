import { formatINR, formatINRCompact } from "@/lib/format";

export function PaymentProgress({ paid, total, compact }: { paid: number; total: number; compact?: boolean }) {
  const percent = total > 0 ? Math.min(100, Math.round((paid / total) * 100)) : 0;
  const fmt = compact ? formatINRCompact : formatINR;
  return (
    <div>
      <div
        className="h-2 overflow-hidden rounded-full bg-green-100"
        role="progressbar"
        aria-valuemin={0}
        aria-valuemax={100}
        aria-valuenow={percent}
        aria-label={`${percent}% paid`}
      >
        <div className="h-full rounded-full bg-green-500 transition-[width] duration-200" style={{ width: `${percent}%` }} />
      </div>
      <p className="tabular mt-1.5 text-[13px] text-muted">
        <span className="font-semibold text-text">{fmt(paid)}</span> of {fmt(total)} paid
      </p>
    </div>
  );
}
