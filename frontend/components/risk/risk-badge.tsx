"use client";

import { Info } from "lucide-react";

import { Chip } from "@/components/ui/chip";
import { Dialog, DialogTrigger, SheetContent } from "@/components/ui/dialog";
import { Tooltip } from "@/components/ui/tooltip";
import type { RiskAssessment } from "@/lib/risk";

const LABEL = { low: "Low", medium: "Medium", high: "High" } as const;
const TONE = { low: "green", medium: "warn", high: "danger" } as const;

/** Risk chip: label + optional expected lateness; tooltip shows the top 3 reasons. */
export function RiskBadge({ risk }: { risk: RiskAssessment | null | undefined }) {
  if (!risk) return <span className="text-xs text-muted">—</span>;
  const text = `${LABEL[risk.level]}${risk.level !== "low" && risk.days_late ? ` · ~${risk.days_late}d late` : ""}`;
  return (
    <Tooltip
      content={
        <ul className="space-y-1">
          {risk.reasons.slice(0, 3).map((r) => (
            <li key={r.text}>• {r.text}</li>
          ))}
        </ul>
      }
    >
      <span tabIndex={0} className="inline-flex rounded-full" aria-label={`${LABEL[risk.level]} late-payment risk. ${risk.reasons[0]?.text ?? ""}`}>
        <Chip tone={TONE[risk.level]} dot={risk.level !== "low"}>
          {text}
        </Chip>
      </span>
    </Tooltip>
  );
}

export function RiskReasons({ risk }: { risk: RiskAssessment }) {
  return (
    <div>
      <ul className="space-y-2">
        {risk.reasons.map((r) => (
          <li key={r.text} className="flex gap-3 rounded-control border border-divider p-3 text-sm">
            <span className="caps mt-0.5 w-6 shrink-0 text-muted">+{r.weight}</span>
            <span>{r.text}</span>
          </li>
        ))}
      </ul>
      <p className="mt-4 text-xs text-muted">
        Rule-based estimate from this invoice and the customer&apos;s own payment record. Each reason adds the points shown; 4+ is
        high, 2–3 medium. It is guidance, not a prediction.
      </p>
    </div>
  );
}

/** "Why?" side sheet. */
export function RiskWhy({ risk }: { risk: RiskAssessment | null | undefined }) {
  if (!risk) return null;
  return (
    <Dialog>
      <DialogTrigger className="inline-flex min-h-11 items-center gap-1 text-sm font-semibold text-green-700 hover:underline">
        <Info className="size-4" aria-hidden /> Why?
      </DialogTrigger>
      <SheetContent title={`${LABEL[risk.level]} late-payment risk`} description="What the estimate is based on">
        <RiskReasons risk={risk} />
      </SheetContent>
    </Dialog>
  );
}
