"use client";

import { addDays, addMonths } from "date-fns";
import { Bookmark, CheckCircle2, Plus, Trash2, TriangleAlert, X } from "lucide-react";
import { useMemo, useState } from "react";
import { toast } from "sonner";

import { MoneyInput } from "@/components/common/money-input";
import { PageHeader } from "@/components/common/page-header";
import { CashChart, type ChartPoint } from "@/components/forecast/cash-chart";
import { Button } from "@/components/ui/button";
import { Card, CardHeader } from "@/components/ui/card";
import { Chip } from "@/components/ui/chip";
import { Field, Input, Select } from "@/components/ui/field";
import { IconButton } from "@/components/ui/icon-button";
import { useCustomers } from "@/lib/api/customers";
import type { Simulation } from "@/lib/api/contracts";
import { errorMessage } from "@/lib/api/errors";
import { useSimulate } from "@/lib/api/finance";
import { useInvoices } from "@/lib/api/invoices";
import { useOrg } from "@/lib/api/org";
import type { SimulationRequest } from "@/lib/api/types";
import { cn } from "@/lib/cn";
import { formatDate, formatINR, isoDate } from "@/lib/format";
import { computeRunway, runwayLabel } from "@/lib/runway";

type Adjustment = SimulationRequest["adjustments"][number];
type Kind = "equipment" | "hire" | "delay" | "expense" | "financing";

const KINDS: { value: Kind; label: string; hint: string }[] = [
  { value: "equipment", label: "Buy equipment", hint: "A one-time purchase, or monthly instalments" },
  { value: "hire", label: "Hire someone", hint: "A new monthly salary" },
  { value: "delay", label: "A customer pays late", hint: "Push one customer's payments back" },
  { value: "expense", label: "Unexpected expense", hint: "Repairs, fines, a big bill" },
  { value: "financing", label: "Get an invoice advance", hint: "Illustrative only — not a lender's offer" },
];

interface Step {
  id: string;
  label: string;
  adjustments: Adjustment[];
}

interface Saved {
  name: string;
  steps: Step[];
  savedAt: string;
}

const uid = () => Math.random().toString(36).slice(2, 10);

export function Simulator() {
  const { orgId } = useOrg();
  const simulate = useSimulate();
  const [steps, setSteps] = useState<Step[]>([]);
  const [result, setResult] = useState<Simulation | null>(null);
  const [name, setName] = useState("");
  const storageKey = `cb.scenarios.${orgId}`;
  const [saved, setSaved] = useState<Saved[]>(() => {
    try {
      return JSON.parse(localStorage.getItem(storageKey) ?? "[]");
    } catch {
      return [];
    }
  });

  const persist = (list: Saved[]) => {
    setSaved(list);
    localStorage.setItem(storageKey, JSON.stringify(list));
  };

  const run = async (list: Step[]) => {
    if (!list.length) return setResult(null);
    try {
      setResult(await simulate.mutateAsync({ adjustments: list.flatMap((s) => s.adjustments), horizon_days: 90, minimum_balance_paise: 0, scenario: "expected" }));
    } catch (error) {
      toast.error(errorMessage(error));
    }
  };

  const add = (step: Step) => {
    const next = [...steps, step];
    setSteps(next);
    void run(next);
  };
  const removeStep = (id: string) => {
    const next = steps.filter((s) => s.id !== id);
    setSteps(next);
    void run(next);
  };

  return (
    <>
      <PageHeader title="What-if simulator" sub="Try a decision before you make it. Nothing here changes your real data." />
      <div className="grid grid-cols-1 items-start gap-5 xl:grid-cols-[400px_minmax(0,1fr)]">
        <div className="flex flex-col gap-5">
          <ScenarioForm onAdd={add} />
          {saved.length ? (
            <Card>
              <CardHeader title="Saved scenarios" />
              <ul className="flex flex-col gap-1">
                {saved.map((s) => (
                  <li key={s.name} className="flex items-center gap-2">
                    <button
                      className="min-h-11 flex-1 truncate rounded-control px-2 text-left text-sm font-medium hover:bg-green-50"
                      onClick={() => {
                        setSteps(s.steps);
                        void run(s.steps);
                      }}
                    >
                      {s.name}
                      <span className="block text-xs font-normal text-muted">
                        {s.steps.length} changes · saved {formatDate(s.savedAt, "d MMM")}
                      </span>
                    </button>
                    <IconButton label={`Delete ${s.name}`} onClick={() => persist(saved.filter((x) => x.name !== s.name))}>
                      <Trash2 />
                    </IconButton>
                  </li>
                ))}
              </ul>
            </Card>
          ) : null}
        </div>
        <div className="flex flex-col gap-5">
          <Card>
            <CardHeader title="Your scenario" sub={steps.length ? undefined : "Add a change on the left to see its effect on your cash."} />
            {steps.length ? (
              <>
                <ul className="flex flex-wrap gap-2">
                  {steps.map((s) => (
                    <li key={s.id} className="flex items-center gap-1 rounded-full border border-border bg-green-50 py-1 pl-3 pr-1 text-[13px]">
                      {s.label}
                      <button aria-label={`Remove ${s.label}`} onClick={() => removeStep(s.id)} className="flex size-7 items-center justify-center rounded-full hover:bg-green-100">
                        <X className="size-3.5" aria-hidden />
                      </button>
                    </li>
                  ))}
                </ul>
                <form
                  className="mt-4 flex flex-wrap items-end gap-2"
                  onSubmit={(e) => {
                    e.preventDefault();
                    const n = name.trim();
                    if (!n) return toast.error("Give the scenario a name to save it.");
                    persist([{ name: n, steps, savedAt: new Date().toISOString() }, ...saved.filter((s) => s.name !== n)].slice(0, 12));
                    toast.success(`Saved “${n}” on this device`);
                    setName("");
                  }}
                >
                  <Field label="Scenario name" className="min-w-0 flex-1">
                    {(p) => <Input {...p} value={name} onChange={(e) => setName(e.target.value)} placeholder="e.g. New cutting machine in Jan" />}
                  </Field>
                  <Button type="submit" variant="secondary">
                    <Bookmark /> Save scenario
                  </Button>
                </form>
              </>
            ) : null}
          </Card>
          {result || simulate.isPending ? <Outcome result={result} pending={simulate.isPending} /> : null}
        </div>
      </div>
    </>
  );
}

function Outcome({ result, pending }: { result: Simulation | null; pending: boolean }) {
  const view = useMemo(() => {
    if (!result) return null;
    const base = computeRunway(result.baseline.timeline);
    const sim = computeRunway(result.simulated.timeline);
    const simulated = new Map(result.simulated.timeline.map((r) => [r.date, r.closing_paise]));
    const data: ChartPoint[] = result.baseline.timeline.map((r) => ({ date: r.date, forecast: r.closing_paise, scenario: simulated.get(r.date) ?? null }));
    return { base, sim, data };
  }, [result]);
  if (!view || !result) {
    return (
      <Card aria-busy={pending}>
        <div className="skeleton h-[300px] rounded-control" />
      </Card>
    );
  }
  const { base, sim } = view;
  const short = !!sim.shortageDate;
  const lost = base.days - sim.days;
  return (
    <Card className={cn(pending && "opacity-70")}>
      <div className={cn("mb-5 flex gap-3 rounded-control p-4", short ? "bg-danger-bg text-danger-fg" : "bg-green-50 text-green-900")}>
        {short ? <TriangleAlert className="mt-0.5 size-5 shrink-0" aria-hidden /> : <CheckCircle2 className="mt-0.5 size-5 shrink-0" aria-hidden />}
        <div>
          <p className="font-semibold">
            {short
              ? `This would leave you short on ${formatDate(sim.shortageDate, "d MMM")}.`
              : "You can cover this with the cash you expect to have."}
          </p>
          <p className="mt-0.5 text-sm opacity-90">
            {short
              ? `Lowest balance ${formatINR(result.simulated.lowest_balance_paise)}. Try a later date, smaller amount, or collecting overdue invoices first.`
              : `Your balance stays above ₹0 for the next ${sim.horizon} days; the lowest point is ${formatINR(result.simulated.lowest_balance_paise)} on ${formatDate(result.simulated.lowest_balance_date, "d MMM")}.`}
          </p>
        </div>
      </div>
      <div className="grid grid-cols-3 gap-3">
        <Compare label="Days of cash" before={runwayLabel(base)} after={runwayLabel(sim)} worse={lost > 0} />
        <Compare label="Lowest point" before={formatINR(result.baseline.lowest_balance_paise)} after={formatINR(result.simulated.lowest_balance_paise)} worse={result.difference.lowest_balance_paise < 0} />
        <Compare label="In 90 days" before={formatINR(result.baseline.closing_balance_paise)} after={formatINR(result.simulated.closing_balance_paise)} worse={result.difference.closing_balance_paise < 0} />
      </div>
      <div className="mt-5">
        <CashChart data={view.data} today={result.start_date} lowPoint={sim.lowPoint} scenarioLabel="With this change" height={280} />
      </div>
      <p className="mt-3 text-xs text-muted">{result.disclaimer}</p>
    </Card>
  );
}

function Compare({ label, before, after, worse }: { label: string; before: string; after: string; worse: boolean }) {
  return (
    <div className="rounded-control border border-divider p-3">
      <p className="caps text-muted">{label}</p>
      <p className={cn("tabular mt-1 text-base font-bold md:text-lg", worse ? "text-danger-fg" : "text-green-950")}>{after}</p>
      <p className="tabular text-xs text-muted">was {before}</p>
    </div>
  );
}

function ScenarioForm({ onAdd }: { onAdd: (step: Step) => void }) {
  const customers = useCustomers();
  const invoices = useInvoices();
  const [kind, setKind] = useState<Kind>("equipment");
  const [amount, setAmount] = useState<number | null>(null);
  const [date, setDate] = useState(isoDate(addDays(new Date(), 14)));
  const [months, setMonths] = useState(1);
  const [customer, setCustomer] = useState("");
  const [delay, setDelay] = useState(30);
  const [invoice, setInvoice] = useState("");
  const [error, setError] = useState<string>();
  const open = (invoices.data ?? []).filter((i) => i.status === "issued" && i.payment_status !== "paid" && i.dispute_status !== "open");
  const names = new Map((customers.data ?? []).map((c) => [c.id, c.name]));

  const submit = () => {
    setError(undefined);
    const needAmount = kind === "equipment" || kind === "hire" || kind === "expense";
    if (needAmount && (!amount || amount <= 0)) return setError("Enter an amount.");
    if (kind === "delay" && !customer) return setError("Choose a customer.");
    if (kind === "financing" && !invoice) return setError("Choose an invoice.");
    const a = amount ?? 0;
    let step: Step;
    switch (kind) {
      case "equipment":
        step =
          months > 1
            ? {
                id: uid(),
                label: `Equipment ${formatINR(a)}/mo × ${months}`,
                adjustments: Array.from({ length: months }, (_, m) => ({ type: "equipment_purchase" as const, amount_paise: a, date: isoDate(addMonths(new Date(date), m)), label: "Equipment instalment" })),
              }
            : { id: uid(), label: `Equipment ${formatINR(a)} on ${formatDate(date, "d MMM")}`, adjustments: [{ type: "equipment_purchase", amount_paise: a, date, label: "Equipment purchase" }] };
        break;
      case "hire":
        step = { id: uid(), label: `Hire at ${formatINR(a)}/mo from ${formatDate(date, "d MMM")}`, adjustments: [{ type: "additional_employee", monthly_cost_paise: a, months: Math.max(1, months), start_date: date, label: "New hire" }] };
        break;
      case "expense":
        step = { id: uid(), label: `Expense ${formatINR(a)} on ${formatDate(date, "d MMM")}`, adjustments: [{ type: "unexpected_expense", amount_paise: a, date, label: "Unexpected expense" }] };
        break;
      case "delay":
        step = { id: uid(), label: `${names.get(customer) ?? "Customer"} pays ${delay}d late`, adjustments: [{ type: "delayed_customer_payment", customer_id: customer, delay_days: delay }] };
        break;
      case "financing": {
        const inv = open.find((i) => i.id === invoice);
        step = { id: uid(), label: `Advance on ${inv?.number ?? "invoice"}`, adjustments: [{ type: "invoice_financing", invoice_id: invoice, profile_code: "illustrative_a", disbursal_date: isoDate(new Date()) }] };
        break;
      }
    }
    onAdd(step);
    setAmount(null);
  };

  return (
    <Card>
      <CardHeader title="Add a change" />
      <fieldset className="flex flex-col gap-2">
        <legend className="sr-only">Type of change</legend>
        {KINDS.map((k) => (
          <label key={k.value} className={cn("flex min-h-11 cursor-pointer items-start gap-3 rounded-control border p-3 text-sm", kind === k.value ? "border-green-700 bg-green-50" : "border-divider hover:bg-green-50/50")}>
            <input type="radio" name="kind" value={k.value} checked={kind === k.value} onChange={() => { setKind(k.value); setMonths(k.value === "hire" ? 12 : 1); setError(undefined); }} className="mt-1 accent-green-700" />
            <span>
              <span className="block font-semibold text-green-950">{k.label}</span>
              <span className="text-[13px] text-muted">{k.hint}</span>
            </span>
          </label>
        ))}
      </fieldset>
      <div className="mt-4 grid gap-4 sm:grid-cols-2 xl:grid-cols-1">
        {kind === "equipment" || kind === "hire" || kind === "expense" ? (
          <>
            <Field label={kind === "hire" ? "Monthly salary" : kind === "equipment" && months > 1 ? "Monthly instalment" : "Amount"} error={error}>
              {(p) => <MoneyInput {...p} value={amount} onChange={setAmount} />}
            </Field>
            <Field label={kind === "hire" ? "Start date" : "Date"}>
              {(p) => <Input {...p} type="date" value={date} min={isoDate(new Date())} onChange={(e) => setDate(e.target.value)} />}
            </Field>
            {kind !== "expense" ? (
              <Field label={kind === "hire" ? "For how many months" : "Pay over"}>
                {(p) => (
                  <Select {...p} value={months} onChange={(e) => setMonths(Number(e.target.value))}>
                    {(kind === "hire" ? [3, 6, 12] : [1, 3, 6, 12]).map((m) => (
                      <option key={m} value={m}>
                        {m === 1 ? "Pay at once" : `${m} months`}
                      </option>
                    ))}
                  </Select>
                )}
              </Field>
            ) : null}
          </>
        ) : null}
        {kind === "delay" ? (
          <>
            <Field label="Customer" error={error}>
              {(p) => (
                <Select {...p} value={customer} onChange={(e) => setCustomer(e.target.value)}>
                  <option value="">Choose a customer</option>
                  {(customers.data ?? []).map((c) => (
                    <option key={c.id} value={c.id}>
                      {c.name}
                    </option>
                  ))}
                </Select>
              )}
            </Field>
            <Field label="How late">
              {(p) => (
                <Select {...p} value={delay} onChange={(e) => setDelay(Number(e.target.value))}>
                  {[15, 30, 45, 60].map((d) => (
                    <option key={d} value={d}>
                      {d} days
                    </option>
                  ))}
                </Select>
              )}
            </Field>
          </>
        ) : null}
        {kind === "financing" ? (
          <Field label="Invoice to borrow against" hint="Uses an illustrative 80% advance; real terms vary by lender." error={error}>
            {(p) => (
              <Select {...p} value={invoice} onChange={(e) => setInvoice(e.target.value)}>
                <option value="">Choose an open invoice</option>
                {open.map((i) => (
                  <option key={i.id} value={i.id}>
                    {i.number} · {names.get(i.customer_id ?? "") ?? ""} · {formatINR(i.outstanding_paise)}
                  </option>
                ))}
              </Select>
            )}
          </Field>
        ) : null}
      </div>
      <Button className="mt-4 w-full" onClick={submit}>
        <Plus /> Add to scenario
      </Button>
      <p className="mt-3 text-xs text-muted">
        Compared against your expected forecast. <Chip tone="neutral">Not saved to your books</Chip>
      </p>
    </Card>
  );
}
