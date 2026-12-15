import { differenceInCalendarDays, format, isValid, parseISO } from "date-fns";

const inr = new Intl.NumberFormat("en-IN", {
  style: "currency",
  currency: "INR",
  maximumFractionDigits: 0,
  minimumFractionDigits: 0,
});
const inrPaise = new Intl.NumberFormat("en-IN", {
  style: "currency",
  currency: "INR",
  minimumFractionDigits: 2,
  maximumFractionDigits: 2,
});

/** Paise (integer, from the backend) → "₹1,50,000". Shows paise only when non-zero. */
export function formatINR(paise: number | null | undefined, opts: { exact?: boolean } = {}): string {
  if (paise == null || !Number.isFinite(paise)) return "—";
  const rupees = paise / 100;
  if (opts.exact || paise % 100 !== 0) return inrPaise.format(rupees);
  return inr.format(rupees);
}

/** Compact form for charts and tight tiles: ₹1.5L, ₹2.3Cr, ₹45K. */
export function formatINRCompact(paise: number | null | undefined): string {
  if (paise == null || !Number.isFinite(paise)) return "—";
  const rupees = paise / 100;
  const sign = rupees < 0 ? "-" : "";
  const abs = Math.abs(rupees);
  const trim = (n: number) => String(Number(n.toFixed(n >= 100 ? 0 : 1)));
  if (abs >= 1e7) return `${sign}₹${trim(abs / 1e7)}Cr`;
  if (abs >= 1e5) return `${sign}₹${trim(abs / 1e5)}L`;
  if (abs >= 1e3) return `${sign}₹${trim(abs / 1e3)}K`;
  return `${sign}₹${Math.round(abs)}`;
}

/** Rupee text typed by a user → integer paise, or null when it is not a valid amount. */
export function parseRupeesToPaise(input: string): number | null {
  const cleaned = input.replace(/[₹,\s]/g, "");
  if (!/^\d+(\.\d{1,2})?$/.test(cleaned)) return null;
  const [whole, fraction = ""] = cleaned.split(".");
  return Number(whole) * 100 + Number(fraction.padEnd(2, "0"));
}

export function toDate(value: string | Date | null | undefined): Date | null {
  if (!value) return null;
  const date = typeof value === "string" ? parseISO(value) : value;
  return isValid(date) ? date : null;
}

/** "15 Dec 2026" */
export function formatDate(value: string | Date | null | undefined, pattern = "d MMM yyyy"): string {
  const date = toDate(value);
  return date ? format(date, pattern) : "—";
}

/** "Due today", "Due in 5 days", "Overdue 13d" */
export function relativeDue(due: string | Date | null | undefined, today: Date = new Date()): string {
  const date = toDate(due);
  if (!date) return "No due date";
  const days = differenceInCalendarDays(date, today);
  if (days === 0) return "Due today";
  if (days === 1) return "Due tomorrow";
  if (days > 1) return `Due in ${days} days`;
  return `Overdue ${-days}d`;
}

export function daysBetween(from: string | Date, to: string | Date): number {
  const a = toDate(from);
  const b = toDate(to);
  return a && b ? differenceInCalendarDays(b, a) : 0;
}

export function isoDate(date: Date): string {
  return format(date, "yyyy-MM-dd");
}

export function plural(count: number, one: string, many = `${one}s`): string {
  return `${count} ${count === 1 ? one : many}`;
}
