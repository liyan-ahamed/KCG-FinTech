import { daysBetween } from "./format";

export type RiskLevel = "low" | "medium" | "high";

export interface RiskInput {
  due_date: string | null;
  status: string;
  payment_status: string;
  dispute_status?: string | null;
  outstanding_paise: number;
  total_paise: number;
}

export interface CustomerHistory {
  outstanding_paise?: number;
  overdue_paise?: number;
  /** Average days paid after the due date across this customer's settled invoices. */
  average_days_late?: number | null;
}

export interface RiskReason {
  text: string;
  weight: number;
}

export interface RiskAssessment {
  level: RiskLevel;
  score: number;
  /** Expected lateness in days, when there is evidence for it. */
  days_late: number | null;
  reasons: RiskReason[];
}

/**
 * Late-payment risk for an open receivable. This is a transparent, rule-based estimate from
 * the invoice and the customer's own payment record — not a trained model — so every point is
 * explained in plain English.
 */
export function assessRisk(
  invoice: RiskInput,
  customer: CustomerHistory = {},
  today: Date = new Date(),
): RiskAssessment | null {
  if (invoice.status !== "issued" || invoice.payment_status === "paid" || invoice.outstanding_paise <= 0) {
    return null;
  }
  const reasons: RiskReason[] = [];
  const add = (weight: number, text: string) => reasons.push({ weight, text });
  const overdueDays = invoice.due_date ? Math.max(0, daysBetween(invoice.due_date, today)) : 0;

  if (overdueDays > 30) add(3, `Already ${overdueDays} days past due`);
  else if (overdueDays > 7) add(2, `${overdueDays} days past due`);
  else if (overdueDays > 0) add(1, `Just past due (${overdueDays} days)`);

  if (invoice.dispute_status && ["open", "reviewing"].includes(invoice.dispute_status)) {
    add(2, "Customer has raised a dispute on this invoice");
  }

  const late = customer.average_days_late;
  if (late != null && late >= 15) add(2, `This customer usually pays ${Math.round(late)} days late`);
  else if (late != null && late >= 5) add(1, `This customer often pays a few days late (avg ${Math.round(late)}d)`);

  const outstanding = customer.outstanding_paise ?? 0;
  const share = outstanding > 0 ? (customer.overdue_paise ?? 0) / outstanding : 0;
  if (share >= 0.5) add(2, "Most of this customer's balance is already overdue");
  else if (share >= 0.2) add(1, "Part of this customer's balance is overdue");

  if (invoice.payment_status === "partially_paid" && overdueDays > 0) {
    add(1, "Paid in part, remainder now overdue");
  }

  if (invoice.due_date && overdueDays === 0) {
    const dueIn = daysBetween(today, invoice.due_date);
    if (dueIn <= 7 && share > 0) add(1, `Due in ${dueIn} days with other invoices overdue`);
  }

  const score = reasons.reduce((sum, r) => sum + r.weight, 0);
  reasons.sort((a, b) => b.weight - a.weight);
  const level: RiskLevel = score >= 4 ? "high" : score >= 2 ? "medium" : "low";
  if (reasons.length === 0) reasons.push({ weight: 0, text: "No late-payment signals so far" });
  const daysLate = overdueDays > 0 ? overdueDays : late != null && late > 0 ? Math.round(late) : null;
  return { level, score, days_late: daysLate, reasons };
}

/** Average days late from settled invoices: payment date minus due date, floored at 0. */
export function averageDaysLate(rows: { due_date: string | null; paid_at: string | null }[]): number | null {
  const samples = rows
    .filter((r) => r.due_date && r.paid_at)
    .map((r) => Math.max(0, daysBetween(r.due_date as string, r.paid_at as string)));
  if (samples.length === 0) return null;
  return samples.reduce((a, b) => a + b, 0) / samples.length;
}
