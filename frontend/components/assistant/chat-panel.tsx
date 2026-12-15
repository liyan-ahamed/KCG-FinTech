"use client";

import { Bot, Send } from "lucide-react";
import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import { Line, LineChart, ResponsiveContainer, Tooltip as ChartTooltip, XAxis, YAxis } from "recharts";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/field";
import { useCustomerNames } from "@/lib/api/customers";
import { errorMessage } from "@/lib/api/errors";
import { useForecast, useObligations, useSimulate } from "@/lib/api/finance";
import { useInvoices } from "@/lib/api/invoices";
import { usePayments } from "@/lib/api/payments";
import { detectIntent, parseAmount, parseWhen, SUGGESTED_PROMPTS } from "@/lib/assistant";
import { cn } from "@/lib/cn";
import { daysBetween, formatDate, formatINR, formatINRCompact } from "@/lib/format";
import { computeRunway, runwayLabel } from "@/lib/runway";

interface Message {
  role: "user" | "assistant";
  text: string;
  links?: { href: string; label: string }[];
  chart?: { date: string; today: number; scenario: number }[];
}

const WELCOME: Message = {
  role: "assistant",
  text: "Ask me about who owes you, what's overdue, your days of cash, upcoming bills, or whether you can afford a purchase. I answer only from your CashBridge data.",
};

export function ChatPanel({ compact }: { compact?: boolean }) {
  const [messages, setMessages] = useState<Message[]>([WELCOME]);
  const [input, setInput] = useState("");
  const [busy, setBusy] = useState(false);
  const end = useRef<HTMLDivElement>(null);
  const invoices = useInvoices();
  const names = useCustomerNames();
  const forecast = useForecast();
  const obligations = useObligations();
  const payments = usePayments();
  const simulate = useSimulate();

  useEffect(() => {
    // Only follow the conversation once it has started; don't scroll the page on first render.
    if (messages.length > 1) void end.current?.scrollIntoView({ block: "nearest" });
  }, [messages]);

  async function answer(question: string): Promise<Message> {
    const open = (invoices.data ?? []).filter((i) => i.status === "issued" && i.outstanding_paise > 0);
    switch (detectIntent(question)) {
      case "owes_most": {
        const totals = new Map<string, number>();
        for (const i of open) totals.set(i.customer_id ?? "", (totals.get(i.customer_id ?? "") ?? 0) + i.outstanding_paise);
        const top = [...totals].sort((a, b) => b[1] - a[1]).slice(0, 3);
        if (!top.length) return { role: "assistant", text: "Nobody owes you anything right now." };
        return {
          role: "assistant",
          text: `${names.get(top[0][0]) ?? "A customer"} owes you the most: ${formatINR(top[0][1])}. ${top
            .slice(1)
            .map(([id, v]) => `${names.get(id) ?? "Customer"} ${formatINR(v)}`)
            .join(", ")}${top.length > 1 ? " follow." : ""}`,
          links: top.map(([id]) => ({ href: `/customers/${id}`, label: names.get(id) ?? "Customer" })),
        };
      }
      case "overdue": {
        const overdue = open.filter((i) => i.is_overdue).sort((a, b) => b.outstanding_paise - a.outstanding_paise);
        if (!overdue.length) return { role: "assistant", text: "Nothing is overdue. Nice." };
        const total = overdue.reduce((s, i) => s + i.outstanding_paise, 0);
        return {
          role: "assistant",
          text: `${overdue.length} invoices are overdue, ${formatINR(total)} in total. The largest is ${overdue[0].number} from ${names.get(overdue[0].customer_id ?? "") ?? "a customer"}.`,
          links: overdue.slice(0, 4).map((i) => ({ href: `/invoices/${i.id}`, label: `${i.number} · ${formatINRCompact(i.outstanding_paise)}` })),
        };
      }
      case "runway": {
        const expected = forecast.data?.scenarios.expected;
        if (!expected) return { role: "assistant", text: "I couldn't load your forecast yet. Try again in a moment." };
        const runway = computeRunway(expected.timeline);
        return {
          role: "assistant",
          text: runway.beyondHorizon
            ? `You have more than ${runway.horizon} days of cash on the expected forecast. Lowest point: ${formatINR(runway.lowPoint?.balance_paise)} on ${formatDate(runway.lowPoint?.date)}.`
            : `About ${runwayLabel(runway)} days of cash left. The balance drops below zero on ${formatDate(runway.shortageDate)}.`,
          links: [{ href: "/forecast", label: "Open cash forecast" }],
        };
      }
      case "due_soon": {
        const week = (obligations.data ?? []).filter((o) => daysBetween(new Date(), o.due_date) <= 7);
        if (!week.length) return { role: "assistant", text: "No bills or obligations fall due in the next 7 days." };
        return {
          role: "assistant",
          text: `Due in the next 7 days: ${week.map((o) => `${o.description} ${formatINR(o.amount_paise)} (${formatDate(o.due_date, "d MMM")})`).join("; ")}.`,
          links: [{ href: "/payables", label: "Open payables" }],
        };
      }
      case "collected": {
        const since = Date.now() - 30 * 86_400_000;
        const recent = (payments.data ?? []).filter((p) => p.status === "confirmed" && p.captured_at && new Date(p.captured_at).getTime() >= since);
        const total = recent.reduce((s, p) => s + p.amount_paise, 0);
        return { role: "assistant", text: `You collected ${formatINR(total)} across ${recent.length} payments in the last 30 days.`, links: [{ href: "/payments", label: "Open payments" }] };
      }
      case "afford": {
        const amount = parseAmount(question);
        if (!amount) return { role: "assistant", text: "How much would it cost? For example: “Can I afford a ₹5L machine next month?”" };
        const date = parseWhen(question);
        const result = await simulate.mutateAsync({
          horizon_days: 90,
          scenario: "expected",
          minimum_balance_paise: 0,
          adjustments: [{ type: "equipment_purchase", amount_paise: amount, date, label: "Assistant question" }],
        });
        const before = computeRunway(result.baseline.timeline);
        const after = computeRunway(result.simulated.timeline);
        const safe = after.beyondHorizon || after.days >= 30;
        return {
          role: "assistant",
          text: `Spending ${formatINR(amount)} on ${formatDate(date)}: days of cash go from ${runwayLabel(before)} to ${runwayLabel(after)}. ${
            safe ? "You keep at least 30 days of cash, so it looks affordable." : "That leaves less than 30 days of cash — consider waiting or financing it."
          }`,
          chart: result.baseline.timeline.map((row, i) => ({ date: row.date, today: row.closing_paise, scenario: result.simulated.timeline[i]?.closing_paise ?? row.closing_paise })),
          links: [{ href: "/simulator", label: "Try it in the simulator" }],
        };
      }
      default:
        return { role: "assistant", text: "I can answer questions like the ones below. Pick one or ask in your own words." };
    }
  }

  async function ask(question: string) {
    const q = question.trim();
    if (!q || busy) return;
    setInput("");
    setMessages((m) => [...m, { role: "user", text: q }]);
    setBusy(true);
    try {
      const reply = await answer(q);
      setMessages((m) => [...m, reply]);
    } catch (error) {
      setMessages((m) => [...m, { role: "assistant", text: `I couldn't work that out: ${errorMessage(error)}` }]);
    } finally {
      setBusy(false);
    }
  }

  return (
    <div className={cn("flex flex-col", compact ? "h-full" : "h-[calc(100dvh-260px)] min-h-[420px]")}>
      <p className="mb-3 flex items-center gap-2 rounded-control bg-green-50 px-3 py-2 text-xs text-green-900">
        <Bot className="size-4 shrink-0" aria-hidden />
        Rule-based assistant: it reads your CashBridge data and runs the simulator. It is not a language model and never takes actions.
      </p>
      <div className="flex-1 space-y-3 overflow-y-auto pr-1" role="log" aria-live="polite" aria-label="Conversation">
        {messages.map((m, i) => (
          <div key={i} className={cn("max-w-[90%] rounded-card px-4 py-3 text-sm", m.role === "user" ? "ml-auto bg-green-900 text-white" : "border border-border bg-surface")}>
            <p>{m.text}</p>
            {m.chart ? (
              <div className="mt-3 h-32" aria-label="Cash with and without this purchase">
                <ResponsiveContainer width="100%" height="100%">
                  <LineChart data={m.chart} margin={{ left: 0, right: 8, top: 4, bottom: 0 }}>
                    <XAxis dataKey="date" hide />
                    <YAxis tickFormatter={(v) => formatINRCompact(v)} width={48} tick={{ fontSize: 10 }} />
                    <ChartTooltip formatter={(v) => formatINR(Number(v))} labelFormatter={(l) => formatDate(String(l))} />
                    <Line dataKey="today" name="Today's plan" stroke="var(--green-500)" dot={false} strokeWidth={2} isAnimationActive={false} />
                    <Line dataKey="scenario" name="With this" stroke="var(--danger-dot)" dot={false} strokeWidth={2} strokeDasharray="4 3" isAnimationActive={false} />
                  </LineChart>
                </ResponsiveContainer>
              </div>
            ) : null}
            {m.links?.length ? (
              <div className="mt-2 flex flex-wrap gap-2">
                {m.links.map((l) => (
                  <Link key={l.href + l.label} href={l.href} className="inline-flex min-h-9 items-center rounded-full bg-green-50 px-3 text-xs font-semibold text-green-900 hover:bg-green-100">
                    {l.label}
                  </Link>
                ))}
              </div>
            ) : null}
          </div>
        ))}
        {busy ? <p className="text-sm text-muted">Working it out…</p> : null}
        <div ref={end} />
      </div>
      <div className="mt-3 flex flex-wrap gap-2" aria-label="Suggested questions">
        {SUGGESTED_PROMPTS.map((p) => (
          <button key={p} type="button" onClick={() => ask(p)} className="min-h-9 rounded-full border border-border bg-surface px-3 text-xs font-medium hover:bg-green-50">
            {p}
          </button>
        ))}
      </div>
      <form
        className="mt-3 flex gap-2"
        onSubmit={(e) => {
          e.preventDefault();
          void ask(input);
        }}
      >
        <label htmlFor="assistant-input" className="sr-only">
          Ask a question
        </label>
        <Input id="assistant-input" value={input} onChange={(e) => setInput(e.target.value)} placeholder="e.g. Can I afford a ₹2L hire next month?" />
        <Button type="submit" loading={busy} aria-label="Send question">
          <Send /> Ask
        </Button>
      </form>
    </div>
  );
}
