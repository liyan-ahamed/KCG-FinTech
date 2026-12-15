import type { ReactNode } from "react";

import { cn } from "@/lib/cn";

export type ChipTone = "neutral" | "green" | "paid" | "warn" | "danger" | "dark";

const tones: Record<ChipTone, string> = {
  neutral: "bg-divider text-text",
  green: "bg-green-50 text-green-900",
  paid: "bg-green-200 text-green-950",
  warn: "bg-warn-bg text-warn-fg",
  danger: "bg-danger-bg text-danger-fg",
  dark: "bg-green-900 text-white",
};

export function Chip({ tone = "neutral", children, className, dot }: { tone?: ChipTone; children: ReactNode; className?: string; dot?: boolean }) {
  return (
    <span className={cn("inline-flex items-center gap-1.5 whitespace-nowrap rounded-full px-2.5 py-0.5 text-xs font-semibold", tones[tone], className)}>
      {dot ? <span aria-hidden className={cn("size-1.5 rounded-full", tone === "danger" ? "bg-danger-dot" : tone === "warn" ? "bg-overdue" : "bg-green-500")} /> : null}
      {children}
    </span>
  );
}
