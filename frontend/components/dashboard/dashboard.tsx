"use client";

import { Bell, CheckCircle2, Circle } from "lucide-react";
import Link from "next/link";
import { useMemo } from "react";

import { Async } from "@/components/common/async";
import { KpiCard } from "@/components/common/kpi-card";
import { SkeletonCard, SkeletonChart, SkeletonTable } from "@/components/common/skeletons";
import { CashChart } from "@/components/forecast/cash-chart";
import { InvoiceTable } from "@/components/invoices/invoice-table";
import { Card, CardHeader } from "@/components/ui/card";
import { Tabs, TabsContent, TabsList } from "@/components/ui/tabs";
import { useMe } from "@/lib/api/admin";
import { useCustomers } from "@/lib/api/customers";
import { useCashBalances, useDashboard, useForecast } from "@/lib/api/finance";
import { useInvoiceRows } from "@/lib/api/invoice-rows";
import { useNotifications } from "@/lib/api/notifications";
import { useOrg } from "@/lib/api/org";
import { can } from "@/lib/auth";
import { buildChartData } from "@/lib/chart-data";
import { formatDate, plural } from "@/lib/format";
import { computeRunway } from "@/lib/runway";

import { AttentionList, WarningList } from "./attention-list";
import { QuickCreate } from "./quick-create";
import { RunwayCard } from "./runway-card";

function greeting(now = new Date()) {
  const h = now.getHours();
  return h < 12 ? "Good morning" : h < 17 ? "Good afternoon" : "Good evening";
}

export function Dashboard() {
  const me = useMe();
  const { org, role } = useOrg();
  const first = me.data?.full_name?.split(" ")[0];
  return (
    <div className="flex flex-col gap-6">
      <div>
        <h1 className="text-[22px] font-bold text-green-950 md:text-[26px]">
          {greeting()}
          {first ? `, ${first}` : ""}
        </h1>
        <p className="mt-1 text-sm text-muted">Here&apos;s where {org?.name ?? "your business"} stands today.</p>
      </div>
      <Tabs defaultValue="dashboard">
        <TabsList
          tabs={[
            { value: "dashboard", label: "Dashboard" },
            { value: "start", label: "Getting started" },
            { value: "updates", label: "Updates" },
          ]}
        />
        <TabsContent value="dashboard" className="pt-5">
          <Overview canCreate={can.write(role)} />
        </TabsContent>
        <TabsContent value="start" className="pt-5">
          <GettingStarted />
        </TabsContent>
        <TabsContent value="updates" className="pt-5">
          <Updates />
        </TabsContent>
      </Tabs>
    </div>
  );
}

function Overview({ canCreate }: { canCreate: boolean }) {
  const dashboard = useDashboard();
  const forecast = useForecast();
  const balances = useCashBalances();
  const invoices = useInvoiceRows();
  const { role } = useOrg();

  const runway = useMemo(() => {
    const timeline = forecast.data?.scenarios.expected?.timeline;
    return timeline ? computeRunway(timeline) : null;
  }, [forecast.data]);

  const squeeze = useMemo(() => {
    const d = dashboard.data;
    if (!d) return null;
    const next = d.upcoming_obligations.items.find((i) => !i.is_overdue) ?? d.upcoming_obligations.items[0];
    return next ? { date: next.projected_date, reason: next.label, amount: next.amount_paise } : null;
  }, [dashboard.data]);

  const chart = useMemo(() => (forecast.data ? buildChartData(forecast.data, balances.data ?? [], 30, 30) : []), [forecast.data, balances.data]);

  return (
    <div className="flex flex-col gap-5">
      <Async query={dashboard} skeleton={<div className="grid grid-cols-1 gap-4 md:grid-cols-3"><SkeletonCard /><SkeletonCard /><SkeletonCard /></div>} minHeight={180}>
        {() => {
          const d = dashboard.data!;
          return (
            <>
              <WarningList warnings={d.warnings} />
              <div className="grid grid-cols-1 gap-4 md:grid-cols-2 xl:grid-cols-3">
                <div className="md:col-span-2 xl:col-span-1">
                  {runway ? (
                    <RunwayCard
                      days={runway.days}
                      beyond={runway.beyondHorizon}
                      percent={runway.percent}
                      horizon={runway.horizon}
                      nextSqueeze={squeeze}
                      unverified={!forecast.data?.starting_cash.verified}
                    />
                  ) : (
                    <SkeletonCard className="h-full" />
                  )}
                </div>
                <KpiCard
                  title="Customers owe you"
                  value={d.receivables.outstanding_paise}
                  href="/invoices"
                  sub={`${plural(d.receivables.invoice_count, "open invoice")}`}
                  split={{ current: d.receivables.outstanding_paise - d.receivables.overdue_paise, overdue: d.receivables.overdue_paise }}
                />
                <KpiCard
                  title="You owe"
                  value={d.payables.outstanding_paise}
                  href="/payables"
                  sub={`${plural(d.payables.invoice_count, "bill")} · ${plural(d.upcoming_obligations.count, "upcoming payment")}`}
                  split={{ current: d.payables.outstanding_paise - d.payables.overdue_paise, overdue: d.payables.overdue_paise }}
                />
              </div>
            </>
          );
        }}
      </Async>

      <div className="grid grid-cols-1 items-start gap-4 xl:grid-cols-[minmax(0,2fr)_minmax(0,1fr)]">
        <Card>
          <CardHeader
            title="Cash flow"
            sub="Last 30 days and the next 30"
            action={
              <Link href="/forecast" className="inline-flex min-h-11 items-center text-sm font-semibold text-green-700 hover:underline">
                Full forecast
              </Link>
            }
          />
          <Async query={forecast} skeleton={<SkeletonChart />} minHeight={260}>
            {() => <CashChart data={chart} today={forecast.data!.start_date} lowPoint={runway?.lowPoint} />}
          </Async>
        </Card>
        <div className="flex flex-col gap-4">
          <Async query={dashboard} skeleton={<SkeletonCard lines={5} />}>
            {() => <AttentionList items={dashboard.data!.action_items} />}
          </Async>
          <QuickCreate role={role} />
        </div>
      </div>

      <Card>
        <CardHeader
          title="Recent invoices"
          action={
            <Link href="/invoices" className="inline-flex min-h-11 items-center text-sm font-semibold text-green-700 hover:underline">
              View all
            </Link>
          }
        />
        <Async query={invoices} skeleton={<SkeletonTable rows={5} />}>
          {() => (
            <InvoiceTable
              rows={[...invoices.rows].sort((a, b) => (a.created_at < b.created_at ? 1 : -1))}
              filters={[
                { value: "all", label: "All", predicate: () => true },
                { value: "overdue", label: "Overdue", predicate: (i) => i.status === "issued" && i.is_overdue && i.payment_status !== "paid" },
                { value: "partial", label: "Partly paid", predicate: (i) => i.payment_status === "partially_paid" },
              ]}
              pageSize={5}
              canCreate={canCreate}
            />
          )}
        </Async>
      </Card>
    </div>
  );
}

function GettingStarted() {
  const balances = useCashBalances();
  const customers = useCustomers();
  const invoices = useInvoiceRows();
  const steps = [
    { done: (balances.data?.length ?? 0) > 0, label: "Record today's bank balance", body: "Forecasts start from a verified balance.", href: "/forecast#balance", cta: "Update balance" },
    { done: (customers.data?.length ?? 0) > 0, label: "Add your first customer", body: "Name and phone are enough to start.", href: "/customers?new=1", cta: "Add customer" },
    { done: invoices.rows.some((i) => i.status === "issued"), label: "Issue an invoice", body: "Draft it, then issue it to start tracking.", href: "/invoices/new", cta: "Create invoice" },
    { done: invoices.rows.some((i) => i.paid_paise > 0), label: "Collect a payment", body: "Share a Razorpay Test Mode link and watch it arrive.", href: "/invoices", cta: "Open invoices" },
  ];
  const done = steps.filter((s) => s.done).length;
  return (
    <Card>
      <CardHeader title="Set up CashBridge" sub={`${done} of ${steps.length} done`} />
      <ol className="divide-y divide-divider">
        {steps.map((s) => (
          <li key={s.label} className="flex items-center gap-3 py-3">
            {s.done ? <CheckCircle2 className="size-5 shrink-0 text-green-600" aria-label="Done" /> : <Circle className="size-5 shrink-0 text-border" aria-label="Not done" />}
            <div className="min-w-0 flex-1">
              <p className={`text-sm font-semibold ${s.done ? "text-muted line-through" : "text-green-950"}`}>{s.label}</p>
              <p className="text-[13px] text-muted">{s.body}</p>
            </div>
            {!s.done ? (
              <Link href={s.href} className="inline-flex min-h-11 items-center rounded-control bg-green-50 px-3 text-[13px] font-semibold text-green-900 hover:bg-green-100">
                {s.cta}
              </Link>
            ) : null}
          </li>
        ))}
      </ol>
    </Card>
  );
}

function Updates() {
  const notifications = useNotifications();
  return (
    <Card>
      <CardHeader title="Updates" sub="Payments, reminders and disputes" />
      <Async query={notifications} skeleton={<SkeletonCard lines={5} />}>
        {() =>
          notifications.data!.length === 0 ? (
            <p className="flex items-center gap-2 text-sm text-muted">
              <Bell className="size-4" aria-hidden /> No updates yet. They&apos;ll appear here as invoices fall due and payments arrive.
            </p>
          ) : (
            <ul className="divide-y divide-divider">
              {notifications.data!.map((n) => (
                <li key={n.id} className="flex gap-3 py-3">
                  <span className={`mt-1.5 size-2 shrink-0 rounded-full ${n.read_at ? "bg-border" : "bg-green-600"}`} aria-hidden />
                  <div className="min-w-0 flex-1">
                    <p className="text-sm font-semibold text-green-950">{n.title}</p>
                    <p className="text-[13px] text-muted">{n.body}</p>
                  </div>
                  <span className="shrink-0 text-xs text-muted">{formatDate(n.created_at, "d MMM")}</span>
                  {n.entity_type === "invoice" && n.entity_id ? (
                    <Link href={`/invoices/${n.entity_id}`} className="sr-only focus:not-sr-only">
                      Open invoice
                    </Link>
                  ) : null}
                </li>
              ))}
            </ul>
          )
        }
      </Async>
    </Card>
  );
}

