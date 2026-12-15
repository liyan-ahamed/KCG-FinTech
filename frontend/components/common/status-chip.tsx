import { Chip, type ChipTone } from "@/components/ui/chip";
import type { DisplayStatus } from "@/lib/api/types";

const MAP: Record<DisplayStatus, { label: string; tone: ChipTone }> = {
  draft: { label: "Draft", tone: "neutral" },
  issued: { label: "Issued", tone: "green" },
  link_sent: { label: "Link sent", tone: "green" },
  partially_paid: { label: "Partly paid", tone: "green" },
  paid: { label: "Paid", tone: "paid" },
  overdue: { label: "Overdue", tone: "danger" },
  disputed: { label: "Disputed", tone: "warn" },
  cancelled: { label: "Cancelled", tone: "neutral" },
};

/** Status is never colour alone: every chip carries its label (and days when overdue). */
export function StatusChip({ status, overdueDays }: { status: DisplayStatus; overdueDays?: number }) {
  const { label, tone } = MAP[status];
  return (
    <Chip tone={tone} dot={status === "overdue" || status === "disputed"}>
      {status === "overdue" && overdueDays ? `Overdue ${overdueDays}d` : label}
    </Chip>
  );
}
