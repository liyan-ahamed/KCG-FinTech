import { addDays, addMonths, startOfMonth } from "date-fns";

import { isoDate } from "./format";

export type Intent = "owes_most" | "overdue" | "runway" | "afford" | "due_soon" | "collected" | "help";

/** Keyword intent detection. The assistant is rule-based: no language model is involved. */
export function detectIntent(text: string): Intent {
  const t = text.toLowerCase();
  if (/(afford|buy|purchase|spend|hire|invest)/.test(t)) return "afford";
  if (/(owe|owes|outstanding|biggest debtor|most)/.test(t) && !/overdue/.test(t)) return "owes_most";
  if (/(overdue|late|chase|follow up)/.test(t)) return "overdue";
  if (/(runway|days of cash|cash left|run out|how long)/.test(t)) return "runway";
  if (/(due|pay this week|bills|payable|rent|salary|salaries)/.test(t)) return "due_soon";
  if (/(collect|received|came in|got paid)/.test(t)) return "collected";
  return "help";
}

/** "₹5L", "5 lakh", "50k", "1.2 crore", "₹75,000" → paise. */
export function parseAmount(text: string): number | null {
  const m = text.toLowerCase().replace(/,/g, "").match(/(?:₹|rs\.?|inr)?\s*(\d+(?:\.\d+)?)\s*(l|lakh|lakhs|lac|k|thousand|cr|crore|crores)?\b/);
  if (!m) return null;
  const n = Number(m[1]);
  const unit = m[2] ?? "";
  const mult = /^(l|lakh|lakhs|lac)$/.test(unit) ? 1e5 : /^(k|thousand)$/.test(unit) ? 1e3 : /^(cr|crore|crores)$/.test(unit) ? 1e7 : 1;
  const rupees = n * mult;
  return rupees > 0 ? Math.round(rupees * 100) : null;
}

/** "next month" → 1st of next month; "in 10 days"; "next week"; default: in 7 days. */
export function parseWhen(text: string, today = new Date()): string {
  const t = text.toLowerCase();
  const days = t.match(/in (\d+) days?/);
  if (days) return isoDate(addDays(today, Number(days[1])));
  if (t.includes("next month")) return isoDate(startOfMonth(addMonths(today, 1)));
  if (t.includes("next week")) return isoDate(addDays(today, 7));
  if (/(today|now)/.test(t)) return isoDate(today);
  return isoDate(addDays(today, 7));
}

export const SUGGESTED_PROMPTS = [
  "Who owes me the most?",
  "Can I afford a ₹5L machine next month?",
  "How many days of cash do I have?",
  "What's overdue?",
  "What do I have to pay this week?",
];
