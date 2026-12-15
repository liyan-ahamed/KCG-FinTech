"use client";

import { AlertTriangle, Check, X } from "lucide-react";
import { useState } from "react";
import { toast } from "sonner";

import { Async } from "@/components/common/async";
import { SkeletonCard } from "@/components/common/skeletons";
import { Button } from "@/components/ui/button";
import { Chip } from "@/components/ui/chip";
import { Dialog, SheetContent } from "@/components/ui/dialog";
import { Field, Input } from "@/components/ui/field";
import { useInvoices } from "@/lib/api/invoices";
import { errorMessage } from "@/lib/api/errors";
import { useReviewAction, useTransactionDetail } from "@/lib/api/reconciliation";
import { formatDate, formatINR } from "@/lib/format";

interface Candidate {
  invoice_ids: string[];
  score: number;
  factors?: Record<string, unknown>;
  allocations?: { invoice_id: string; amount_paise: number }[];
}

function asCandidates(value: unknown): Candidate[] {
  return Array.isArray(value) ? (value as Candidate[]).filter((c) => Array.isArray(c?.invoice_ids)) : [];
}

function factorText(factors: Record<string, unknown> | undefined): string[] {
  if (!factors) return [];
  return Object.entries(factors)
    .filter(([key, v]) => key !== "model_score" && key !== "ambiguous" && v !== null && v !== undefined)
    .slice(0, 4)
    .map(([key, v]) =>
      typeof v === "number" ? `${key.replace(/_/g, " ")}: ${Math.round(v * 100)}%` : typeof v === "string" ? v : key.replace(/_/g, " "),
    );
}

/**
 * Human-in-the-loop review of one bank credit. The ML (or rule-based) engine only suggests;
 * nothing is booked until someone approves here.
 */
export function ReviewSheet({ transactionId, open, onOpenChange }: { transactionId: string | null; open: boolean; onOpenChange: (open: boolean) => void }) {
  const detail = useTransactionDetail(open ? transactionId : null);
  const invoices = useInvoices();
  const action = useReviewAction(transactionId ?? "");
  const [rejecting, setRejecting] = useState(false);
  const [reason, setReason] = useState("");
  const [reasonError, setReasonError] = useState<string>();
  const number = new Map((invoices.data ?? []).map((i) => [i.id, i.number]));

  const run = async (fn: () => Promise<unknown>, done: string) => {
    try {
      await fn();
      toast.success(done);
      onOpenChange(false);
      setRejecting(false);
      setReason("");
    } catch (error) {
      toast.error(errorMessage(error));
    }
  };

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <SheetContent title="Review unusual payment" description="Check the suggested match before any money is recorded.">
        <Async query={detail} skeleton={<SkeletonCard lines={6} />}>
          {() => {
            const d = detail.data!;
            const rec = d.latest_recommendation;
            const candidates = asCandidates(rec?.candidates);
            const top = candidates[0];
            const ambiguous =
              candidates.length >= 2 && Math.abs(candidates[0].score - candidates[1].score) < 0.1;
            const open = d.transaction.status === "unmatched" || d.transaction.status === "recommended" || d.transaction.status === "partially_matched";
            return (
              <div className="flex flex-col gap-5">
                <div className="rounded-control bg-green-50 p-4">
                  <p className="tabular text-[22px] font-bold text-green-950">{formatINR(d.transaction.amount_paise)}</p>
                  <p className="mt-1 text-sm text-muted">
                    Received {formatDate(d.transaction.booked_at)} · {d.transaction.description}
                  </p>
                </div>
                {rec ? (
                  <p className="text-xs text-muted">
                    Suggested by the {rec.engine === "ml" ? "machine-learning matcher" : "rule-based matcher"} ({rec.model_version}
                    {rec.fallback_reason ? `, fallback: ${rec.fallback_reason}` : ""}). Scores are a ranking, not a probability.
                  </p>
                ) : null}
                {!rec || candidates.length === 0 ? (
                  <div className="rounded-control border border-divider p-4 text-sm">
                    <p className="font-semibold">No likely invoice found.</p>
                    <p className="mt-1 text-muted">Ask for a fresh suggestion, or mark it as not a customer payment.</p>
                    <Button className="mt-3" variant="secondary" size="sm" loading={action.isPending} onClick={() => run(() => action.mutateAsync({ kind: "recommend" }), "Suggestion refreshed")}>
                      Get a suggestion
                    </Button>
                  </div>
                ) : (
                  <ol className="flex flex-col gap-2">
                    {candidates.slice(0, 3).map((c, i) => (
                      <li key={c.invoice_ids.join()} className={`rounded-control border p-3 ${i === 0 ? "border-green-300 bg-surface" : "border-divider"}`}>
                        <div className="flex items-center justify-between gap-2">
                          <p className="font-semibold">{c.invoice_ids.map((id) => number.get(id) ?? "Invoice").join(" + ")}</p>
                          <Chip tone={i === 0 ? "green" : "neutral"}>Match {Math.round(c.score * 100)}%</Chip>
                        </div>
                        <ul className="mt-1 text-[13px] text-muted">
                          {factorText(c.factors).map((t) => (
                            <li key={t}>• {t}</li>
                          ))}
                        </ul>
                      </li>
                    ))}
                  </ol>
                )}
                {ambiguous ? (
                  <p className="flex gap-2 rounded-control bg-warn-bg p-3 text-sm text-warn-fg">
                    <AlertTriangle className="mt-0.5 size-4 shrink-0" aria-hidden /> The top two matches are close. Approving confirms you checked which invoice this pays.
                  </p>
                ) : null}
                {rejecting ? (
                  <form
                    className="flex flex-col gap-3"
                    onSubmit={(e) => {
                      e.preventDefault();
                      if (!reason.trim()) return setReasonError("Add a short note so the team knows why.");
                      void run(
                        () =>
                          rec && top
                            ? action.mutateAsync({ kind: "reject", recommendation_id: rec.id, reason: reason.trim() })
                            : action.mutateAsync({ kind: "no_match", reason: reason.trim() }),
                        "Marked as an issue. It stays in the review list.",
                      );
                    }}
                  >
                    <Field label="What looks wrong?" error={reasonError}>
                      {(p) => <Input {...p} value={reason} onChange={(e) => { setReason(e.target.value); setReasonError(undefined); }} placeholder="e.g. Not from this customer" />}
                    </Field>
                    <div className="flex gap-2">
                      <Button type="submit" variant="danger" loading={action.isPending}>Mark as issue</Button>
                      <Button variant="ghost" onClick={() => setRejecting(false)}>Go back</Button>
                    </div>
                  </form>
                ) : open ? (
                  <div className="flex flex-wrap gap-2">
                    {rec && top ? (
                      <Button
                        loading={action.isPending}
                        onClick={() =>
                          run(
                            () =>
                              action.mutateAsync({
                                kind: "approve",
                                recommendation_id: rec.id,
                                allocations: top.allocations ?? top.invoice_ids.map((id) => ({ invoice_id: id, amount_paise: d.transaction.amount_paise })),
                                acknowledge_ambiguity: ambiguous,
                              }),
                            `Recorded ${formatINR(d.transaction.amount_paise)} against ${top.invoice_ids.map((id) => number.get(id) ?? "the invoice").join(", ")}`,
                          )
                        }
                      >
                        <Check /> Approve match
                      </Button>
                    ) : null}
                    <Button variant="secondary" onClick={() => setRejecting(true)}>
                      <X /> Mark as issue
                    </Button>
                  </div>
                ) : (
                  <p className="text-sm text-muted">This payment has already been handled.</p>
                )}
              </div>
            );
          }}
        </Async>
      </SheetContent>
    </Dialog>
  );
}
