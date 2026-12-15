"use client";

import { zodResolver } from "@hookform/resolvers/zod";
import { Info } from "lucide-react";
import { useMemo, useState } from "react";
import { Controller, useForm } from "react-hook-form";
import { toast } from "sonner";
import { z } from "zod";

import { Async } from "@/components/common/async";
import { MoneyInput } from "@/components/common/money-input";
import { PageHeader } from "@/components/common/page-header";
import { SkeletonCard, SkeletonChart } from "@/components/common/skeletons";
import { WarningList } from "@/components/dashboard/attention-list";
import { Button } from "@/components/ui/button";
import { Card, CardHeader } from "@/components/ui/card";
import { Field, Input } from "@/components/ui/field";
import { errorMessage } from "@/lib/api/errors";
import { useCashBalances, useForecast, useRecordCashBalance } from "@/lib/api/finance";
import type { CashFlow } from "@/lib/api/contracts";
import { useOrg } from "@/lib/api/org";
import { can } from "@/lib/auth";
import { buildChartData } from "@/lib/chart-data";
import { cn } from "@/lib/cn";
import { formatDate, formatINR, isoDate } from "@/lib/format";
import { computeRunway, runwayLabel } from "@/lib/runway";

import { CashChart } from "./cash-chart";

const SCENARIOS = [
  { value: "conservative", label: "Cautious" },
  { value: "expected", label: "Expected" },
  { value: "optimistic", label: "Hopeful" },
] as const;

function weekly(forecast: CashFlow, scenario: string) {
  const timeline = forecast.scenarios[scenario]?.timeline ?? [];
  const weeks: { start: string; inflow: number; outflow: number; closing: number }[] = [];
  timeline.slice(1).forEach((row, i) => {
    if (i % 7 === 0) weeks.push({ start: row.date, inflow: 0, outflow: 0, closing: row.closing_paise });
    const w = weeks[weeks.length - 1];
    w.inflow += row.inflow_paise;
    w.outflow += row.outflow_paise;
    w.closing = row.closing_paise;
  });
  return weeks;
}

export function ForecastPage() {
  const forecast = useForecast();
  const balances = useCashBalances();
  const { role } = useOrg();
  const [scenario, setScenario] = useState<string>("expected");
  const result = forecast.data?.scenarios[scenario];
  const runway = useMemo(() => (result ? computeRunway(result.timeline) : null), [result]);
  const chart = useMemo(() => {
    if (!forecast.data) return [];
    const rows = buildChartData(forecast.data, balances.data ?? [], 30, 90);
    if (scenario === "expected") return rows;
    const alt = new Map(result?.timeline.map((r) => [r.date, r.closing_paise]));
    return rows.map((r) => (r.forecast != null ? { ...r, forecast: alt.get(r.date) ?? r.forecast } : r));
  }, [forecast.data, balances.data, scenario, result]);

  return (
    <>
      <PageHeader title="Cash forecast" sub="Next 90 days, from your verified balance, open invoices and planned payments" />
      <div className="flex flex-col gap-5">
        <Async query={forecast} skeleton={<SkeletonChart height={320} />} minHeight={320}>
          {() => {
            const f = forecast.data!;
            const r = result!;
            return (
              <>
                <WarningList warnings={f.warnings} />
                <div className="grid grid-cols-2 gap-3 lg:grid-cols-4">
                  <Stat label="Today" value={formatINR(r.opening_balance_paise)} sub={f.starting_cash.verified ? "Verified balance" : "No verified balance yet"} />
                  <Stat label="Days of cash" value={runway ? runwayLabel(runway) : "—"} sub={runway?.shortageDate ? `Runs short ${formatDate(runway.shortageDate, "d MMM")}` : "No shortage in 90 days"} danger={!!runway?.shortageDate} />
                  <Stat label="Lowest point" value={formatINR(r.lowest_balance_paise)} sub={formatDate(r.lowest_balance_date, "d MMM")} danger={r.lowest_balance_paise < 0} />
                  <Stat label="In 90 days" value={formatINR(r.closing_balance_paise)} sub={`${formatINR(r.total_inflow_paise)} in · ${formatINR(r.total_outflow_paise)} out`} />
                </div>
                <Card>
                  <CardHeader
                    title="Balance over time"
                    action={
                      <div role="radiogroup" aria-label="Forecast scenario" className="flex rounded-control border border-border p-0.5">
                        {SCENARIOS.map((s) => (
                          <button
                            key={s.value}
                            role="radio"
                            aria-checked={scenario === s.value}
                            onClick={() => setScenario(s.value)}
                            className={cn("min-h-9 rounded-[8px] px-3 text-[13px] font-medium", scenario === s.value ? "bg-green-900 text-white" : "text-muted hover:text-text")}
                          >
                            {s.label}
                          </button>
                        ))}
                      </div>
                    }
                  />
                  <CashChart data={chart} today={f.start_date} lowPoint={runway?.lowPoint} height={320} />
                  <p className="mt-3 flex gap-2 text-xs text-muted">
                    <Info className="mt-0.5 size-3.5 shrink-0" aria-hidden /> {f.disclaimer} Disputed invoices are left out until resolved.
                  </p>
                </Card>
                <Card>
                  <CardHeader title="Week by week" sub={`${SCENARIOS.find((s) => s.value === scenario)?.label} view`} />
                  <div className="overflow-x-auto">
                    <table className="w-full text-[13px] sm:text-sm">
                      <thead>
                        <tr className="border-b border-divider text-left">
                          <th scope="col" className="caps py-2 font-semibold text-muted">Week of</th>
                          <th scope="col" className="caps py-2 text-right font-semibold text-muted">Money in</th>
                          <th scope="col" className="caps py-2 text-right font-semibold text-muted">Money out</th>
                          <th scope="col" className="caps py-2 text-right font-semibold text-muted">Balance</th>
                        </tr>
                      </thead>
                      <tbody className="tabular">
                        {weekly(f, scenario).map((w) => (
                          <tr key={w.start} className="border-b border-divider last:border-0">
                            <td className="py-2.5">{formatDate(w.start, "d MMM")}</td>
                            <td className="py-2.5 text-right text-green-700">{w.inflow ? `+${formatINR(w.inflow)}` : "—"}</td>
                            <td className="py-2.5 text-right">{w.outflow ? `−${formatINR(w.outflow)}` : "—"}</td>
                            <td className={cn("py-2.5 text-right font-semibold", w.closing < 0 && "text-danger-fg")}>{formatINR(w.closing)}</td>
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </Card>
              </>
            );
          }}
        </Async>
        {can.finance(role) ? <BalanceForm /> : null}
      </div>
    </>
  );
}

function Stat({ label, value, sub, danger }: { label: string; value: string; sub: string; danger?: boolean }) {
  return (
    <div className="rounded-card border border-border bg-surface p-4">
      <p className="caps text-muted">{label}</p>
      <p className={cn("tabular mt-1.5 text-lg font-bold md:text-xl", danger ? "text-danger-fg" : "text-green-950")}>{value}</p>
      <p className="mt-0.5 text-xs text-muted">{sub}</p>
    </div>
  );
}

const balanceSchema = z.object({
  account_label: z.string().trim().min(1, "Name the account, e.g. HDFC Current."),
  balance_paise: z.number({ error: "Enter the balance shown in your bank app." }).int(),
  as_of: z.string().min(1, "Pick the date of this balance."),
});

function BalanceForm() {
  const balances = useCashBalances();
  const record = useRecordCashBalance();
  const last = balances.data?.[0];
  const form = useForm<z.infer<typeof balanceSchema>>({
    resolver: zodResolver(balanceSchema),
    mode: "onBlur",
    reValidateMode: "onChange",
    values: { account_label: last?.account_label ?? "Main current account", balance_paise: undefined as unknown as number, as_of: isoDate(new Date()) },
  });
  const { errors } = form.formState;
  return (
    <Card id="balance" className="scroll-mt-24">
      <CardHeader
        title="Update bank balance"
        sub={last ? `Last recorded ${formatINR(last.balance_paise)} on ${formatDate(last.as_of)}` : "The forecast starts from ₹0 until you record one."}
      />
      <Async query={balances} skeleton={<SkeletonCard lines={2} />}>
        {() => (
          <form
            noValidate
            className="grid grid-cols-1 gap-4 sm:grid-cols-[minmax(0,1fr)_200px_170px_auto] sm:items-start"
            onSubmit={form.handleSubmit(async (v) => {
              try {
                await record.mutateAsync({ ...v, as_of: new Date(`${v.as_of}T${new Date().toTimeString().slice(0, 8)}`).toISOString(), kind: "bank", source: "manual_entry" });
                toast.success(`Balance of ${formatINR(v.balance_paise)} recorded. Forecast updated.`);
                form.reset({ ...v, balance_paise: undefined as unknown as number });
              } catch (error) {
                toast.error(errorMessage(error));
              }
            })}
          >
            <Field label="Account" error={errors.account_label?.message}>
              {(p) => <Input {...p} {...form.register("account_label")} />}
            </Field>
            <Field label="Balance" error={errors.balance_paise?.message}>
              {(p) => (
                <Controller
                  control={form.control}
                  name="balance_paise"
                  render={({ field }) => <MoneyInput {...p} value={field.value} onChange={(v) => field.onChange(v ?? undefined)} onBlur={field.onBlur} />}
                />
              )}
            </Field>
            <Field label="As of" error={errors.as_of?.message}>
              {(p) => <Input {...p} type="date" max={isoDate(new Date())} {...form.register("as_of")} />}
            </Field>
            <Button type="submit" className="sm:mt-[26px]" loading={record.isPending}>
              Save balance
            </Button>
          </form>
        )}
      </Async>
    </Card>
  );
}
