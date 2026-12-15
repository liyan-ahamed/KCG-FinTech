import type { ChipTone } from "@/components/ui/chip";
import type { Dispute } from "@/lib/api/types";

export const DISPUTE_STATUS: Record<Dispute["status"], { label: string; tone: ChipTone }> = {
  open: { label: "New", tone: "warn" },
  reviewing: { label: "Reviewing", tone: "warn" },
  awaiting_customer: { label: "Waiting on customer", tone: "neutral" },
  resolved: { label: "Resolved", tone: "paid" },
  rejected: { label: "Closed — not upheld", tone: "neutral" },
};

export const DISPUTE_CATEGORY: Record<Dispute["category"], string> = {
  general: "General query",
  incorrect_amount: "Amount looks wrong",
  incomplete_delivery: "Delivery incomplete",
  quality_issue: "Quality issue",
  missing_documents: "Missing documents",
  approval_delay: "Waiting for approval",
  expected_payment_date: "Payment date",
};

export const isOpenDispute = (d: Dispute) => d.status !== "resolved" && d.status !== "rejected";
