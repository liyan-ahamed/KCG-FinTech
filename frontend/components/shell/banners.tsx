"use client";

import { FlaskConical, Sparkles } from "lucide-react";

import { getMode } from "@/lib/auth";

/**
 * The backend only accepts Razorpay Test Mode keys (rzp_test_…), so every payment link is a
 * test link: the banner is always shown (§5.13).
 */
export function TestModeBanner() {
  return (
    <div role="note" className="flex min-h-8 items-center justify-center gap-2 bg-green-950 px-4 py-1.5 text-center text-xs font-medium text-green-100">
      <FlaskConical className="size-3.5 shrink-0" aria-hidden />
      Razorpay Test Mode — no real money moves
    </div>
  );
}

export function DemoBanner() {
  if (getMode() !== "demo") return null;
  return (
    <div role="note" className="flex min-h-8 items-center justify-center gap-2 bg-green-100 px-4 py-1.5 text-center text-xs font-semibold text-green-950">
      <Sparkles className="size-3.5 shrink-0" aria-hidden />
      Demo data — a fictional business, reset when you reload. Nothing is saved.
    </div>
  );
}
