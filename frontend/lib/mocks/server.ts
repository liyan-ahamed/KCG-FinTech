/**
 * In-browser stand-in for the CashBridge API, used only in demo mode. It answers the same
 * paths with the same shapes, keeps state in memory (reset on reload) and runs a simplified
 * version of the backend's cash projection so the demo loop — create invoice → link →
 * payment → dashboard update — works without a server. Nothing here is real money.
 */
import { addDays, addMonths, differenceInCalendarDays, parseISO } from "date-fns";

import type { Invoice } from "@/lib/api/types";
import { isoDate } from "@/lib/format";

import { at, day, log, makeInvoice, makeItem, makeLink, makePayment, ORG_ID, seed, uid, type DemoState } from "./fixtures";

let state: DemoState | null = null;
const db = () => (state ??= seed());

export function resetDemo() {
  state = seed();
}

type Json = Record<string, unknown>;
type Handler = (params: Record<string, string>, query: URLSearchParams, body: Json) => unknown;

class HttpError extends Error {
  constructor(
    readonly status: number,
    message: string,
  ) {
    super(message);
  }
}

const routes: [string, RegExp, string[], Handler][] = [];
function route(method: string, pattern: string, handler: Handler) {
  const names: string[] = [];
  const regex = new RegExp(
    "^/api/v1" + pattern.replace(/\{(\w+)\}/g, (_, name) => (names.push(name), "([^/]+)")) + "$",
  );
  routes.push([method, regex, names, handler]);
}

export async function handleMock(request: Request): Promise<Response> {
  const url = new URL(request.url);
  const body = ["GET", "HEAD"].includes(request.method) ? {} : await request.json().catch(() => ({}));
  await new Promise((r) => setTimeout(r, 120)); // feel like a network call
  for (const [method, regex, names, handler] of routes) {
    const match = url.pathname.match(regex);
    if (method !== request.method || !match) continue;
    const params = Object.fromEntries(names.map((n, i) => [n, decodeURIComponent(match[i + 1])]));
    try {
      const result = handler(params, url.searchParams, body as Json);
      return result === undefined ? new Response(null, { status: 204 }) : Response.json(result, { status: 200 });
    } catch (error) {
      if (error instanceof HttpError) return Response.json({ detail: error.message }, { status: error.status });
      return Response.json({ detail: "Demo server error" }, { status: 500 });
    }
  }
  return Response.json({ detail: "Not available in demo mode" }, { status: 404 });
}

const page = <T,>(items: T[]) => ({ items, next_cursor: null });
const find = <T extends { id: string }>(list: T[], id: string, what = "Item"): T => {
  const item = list.find((x) => x.id === id);
  if (!item) throw new HttpError(404, `${what} not found`);
  return item;
};
const today = () => isoDate(new Date());
const strip = ({ items: _items, ...invoice }: Invoice & { items?: unknown }) => invoice;
const audit = (action: string, entityType: string, entityId: string, after: Json | null = null) =>
  db().audit.unshift(log(db().user.id, action, entityType, entityId, 0, after));

function recompute(invoice: Invoice) {
  const paid = db()
    .payments.flatMap((p) => p.allocations)
    .filter((a) => a.invoice_id === invoice.id && a.status === "active")
    .reduce((s, a) => s + a.amount_paise, 0);
  invoice.paid_paise = paid;
  invoice.outstanding_paise = invoice.total_paise + invoice.adjustments_paise - paid;
  invoice.payment_status = paid === 0 ? "unpaid" : invoice.outstanding_paise <= 0 ? "paid" : "partially_paid";
  invoice.is_overdue =
    invoice.status === "issued" && invoice.outstanding_paise > 0 && !!invoice.due_date && invoice.due_date < today();
  invoice.updated_at = new Date().toISOString();
}

function detail(invoice: Invoice & { items: unknown[] }) {
  return {
    ...invoice,
    payments: db()
      .payments.filter((p) => p.allocations.some((a) => a.invoice_id === invoice.id))
      .map((p) => {
        const allocation = p.allocations.find((a) => a.invoice_id === invoice.id)!;
        return {
          allocation_id: allocation.id,
          payment_id: p.id,
          amount_paise: allocation.amount_paise,
          allocation_status: allocation.status,
          method: p.method,
          payment_status: p.status,
          allocated_at: allocation.created_at,
        };
      }),
  };
}

function balance(partyId: string) {
  const list = db().invoices.filter((i) => (i.customer_id ?? i.supplier_id) === partyId && i.status !== "void");
  const open = list.filter((i) => i.status === "issued" && i.outstanding_paise > 0);
  return {
    invoice_count: list.length,
    open_invoice_count: open.length,
    total_invoiced_paise: list.reduce((s, i) => s + i.total_paise, 0),
    outstanding_paise: open.reduce((s, i) => s + i.outstanding_paise, 0),
    overdue_paise: open.filter((i) => i.is_overdue).reduce((s, i) => s + i.outstanding_paise, 0),
    currency: "INR",
  };
}

// --- projection ------------------------------------------------------------------------------

const SCENARIOS = {
  conservative: { rate: 0.8, delay: 21 },
  expected: { rate: 1, delay: 7 },
  optimistic: { rate: 1, delay: 0 },
} as const;

interface Flow {
  date: string;
  amount: number;
  certainty: "expected" | "committed";
  invoiceId?: string;
}

function openingBalance() {
  const latest = [...db().balances].sort((a, b) => (a.as_of < b.as_of ? 1 : -1))[0];
  return latest?.balance_paise ?? 0;
}

function baseFlows(scenario: keyof typeof SCENARIOS, start: string, horizon: number): Flow[] {
  const { rate, delay } = SCENARIOS[scenario];
  const flows: Flow[] = [];
  const end = isoDate(addDays(parseISO(start), horizon));
  for (const invoice of db().invoices) {
    if (invoice.status !== "issued" || invoice.outstanding_paise <= 0 || !invoice.due_date) continue;
    if (invoice.kind === "payable") {
      flows.push({ date: invoice.due_date < start ? start : invoice.due_date, amount: -invoice.outstanding_paise, certainty: "committed" });
      continue;
    }
    if (invoice.dispute_status === "open" || invoice.dispute_status === "reviewing") continue; // disputed: excluded
    const expected = isoDate(addDays(parseISO(invoice.due_date), delay));
    const date = expected < start ? isoDate(addDays(parseISO(start), Math.min(14, delay + 3))) : expected;
    flows.push({ date, amount: Math.round(invoice.outstanding_paise * rate), certainty: "expected", invoiceId: invoice.id });
  }
  for (const obligation of db().obligations) {
    if (obligation.status !== "planned") continue;
    let date = parseISO(obligation.due_date);
    while (isoDate(date) <= end) {
      flows.push({ date: isoDate(date) < start ? start : isoDate(date), amount: -obligation.amount_paise, certainty: "committed" });
      if (obligation.recurrence !== "monthly") break;
      date = addMonths(date, 1);
    }
  }
  return flows;
}

function run(flows: Flow[], start: string, horizon: number, opening: number) {
  const byDay = new Map<string, Flow[]>();
  for (const flow of flows) byDay.set(flow.date, [...(byDay.get(flow.date) ?? []), flow]);
  const timeline = [];
  let balance = opening;
  let confirmed = opening;
  let lowest = { value: opening, date: start };
  let shortage: string | null = null;
  let inflowTotal = 0;
  let outflowTotal = 0;
  for (let offset = 0; offset <= horizon; offset++) {
    const date = isoDate(addDays(parseISO(start), offset));
    const todays = byDay.get(date) ?? [];
    const inflow = todays.filter((f) => f.amount > 0).reduce((s, f) => s + f.amount, 0);
    const outflow = todays.filter((f) => f.amount < 0).reduce((s, f) => s - f.amount, 0);
    const opening_paise = balance;
    balance += inflow - outflow;
    confirmed -= outflow;
    inflowTotal += inflow;
    outflowTotal += outflow;
    if (balance < lowest.value) lowest = { value: balance, date };
    if (!shortage && balance < 0) shortage = date;
    timeline.push({
      date,
      opening_paise,
      settlements_in_paise: 0,
      committed_in_paise: 0,
      expected_in_paise: inflow,
      simulated_in_paise: 0,
      outflow_paise: outflow,
      inflow_paise: inflow,
      net_paise: inflow - outflow,
      closing_paise: balance,
      confirmed_closing_paise: confirmed,
      below_minimum: balance < 0,
    });
  }
  return {
    start_date: start,
    end_date: timeline[timeline.length - 1].date,
    horizon_days: horizon,
    opening_balance_paise: opening,
    minimum_balance_paise: 0,
    closing_balance_paise: balance,
    confirmed_closing_balance_paise: confirmed,
    total_inflow_paise: inflowTotal,
    total_outflow_paise: outflowTotal,
    lowest_balance_paise: lowest.value,
    lowest_balance_date: lowest.date,
    earliest_shortage_date: shortage,
    shortage_amount_paise: shortage ? -lowest.value : 0,
    max_shortfall_paise: Math.max(0, -lowest.value),
    timeline,
  };
}

function project(horizon: number) {
  const start = today();
  const opening = openingBalance();
  const scenarios = Object.fromEntries(
    (Object.keys(SCENARIOS) as (keyof typeof SCENARIOS)[]).map((s) => [s, run(baseFlows(s, start, horizon), start, horizon, opening)]),
  );
  return {
    generated_at: new Date().toISOString(),
    start_date: start,
    horizon_days: horizon,
    starting_cash: { confirmed_paise: opening, verified: db().balances.length > 0 },
    scenarios,
    warnings: [],
    disclaimer: "Demo projection over sample data. Projected collections are estimates, not guaranteed funds.",
  };
}

// --- routes ----------------------------------------------------------------------------------

route("GET", "/auth/me", () => db().user);
route("GET", "/organizations", () => page([db().org]));
route("GET", "/organizations/{org}/memberships", () =>
  page([
    { id: uid("mem"), organization_id: ORG_ID, user_id: db().user.id, role: "owner", is_active: true, email: db().user.email, full_name: db().user.full_name, created_at: at(-300) },
  ]),
);
route("GET", "/organizations/{org}/audit-logs", () => page(db().audit));

route("GET", "/organizations/{org}/customers", (_, q) => {
  const term = (q.get("q") ?? "").toLowerCase();
  return page(db().customers.filter((c) => c.name.toLowerCase().includes(term)));
});
route("POST", "/organizations/{org}/customers", (_, __, body) => {
  if (!String(body.name ?? "").trim()) throw new HttpError(422, "name is required");
  const customer = { ...db().customers[0], id: uid("cust"), name: String(body.name), email: (body.email as string) ?? null, phone: (body.phone as string) ?? null, created_at: new Date().toISOString() };
  db().customers.push(customer);
  audit("customer.created", "customer", customer.id);
  return customer;
});
route("GET", "/organizations/{org}/customers/{id}", (p) => ({ ...find(db().customers, p.id, "Customer"), balance: balance(p.id) }));
route("GET", "/organizations/{org}/suppliers", () => page(db().suppliers));
route("POST", "/organizations/{org}/suppliers", (_, __, body) => {
  const supplier = { ...db().suppliers[0], id: uid("supp"), name: String(body.name), created_at: new Date().toISOString() };
  db().suppliers.push(supplier);
  return supplier;
});

route("GET", "/organizations/{org}/invoices", (_, q) => {
  let list = db().invoices.filter((i) => i.kind === (q.get("kind") ?? "receivable"));
  const term = (q.get("q") ?? "").toLowerCase();
  if (term) {
    const names = new Map([...db().customers, ...db().suppliers].map((c) => [c.id, c.name.toLowerCase()]));
    list = list.filter((i) => i.number.toLowerCase().includes(term) || names.get(i.customer_id ?? i.supplier_id ?? "")?.includes(term));
  }
  if (q.get("overdue") === "true") list = list.filter((i) => i.is_overdue);
  if (q.get("payment_status")) list = list.filter((i) => i.payment_status === q.get("payment_status"));
  if (q.get("customer_id")) list = list.filter((i) => i.customer_id === q.get("customer_id"));
  return page([...list].sort((a, b) => (a.created_at < b.created_at ? 1 : -1)).map(strip));
});
route("POST", "/organizations/{org}/invoices", (_, __, body) => {
  if (db().invoices.some((i) => i.number === body.number)) throw new HttpError(409, "Invoice number already exists");
  const items = (body.items as Json[]).map((it, n) =>
    makeItem(String(it.description), Number(it.quantity), Number(it.unit_price_paise), Number(it.tax_rate_bps ?? 0), n),
  );
  const total = items.reduce((s, i) => s + i.line_total_paise, 0);
  const invoice = makeInvoice(
    { number: String(body.number), party: "", issue: 0, due: 0, total, status: "draft", item: "" },
    String(body.customer_id ?? body.supplier_id),
  );
  Object.assign(invoice, {
    kind: body.kind ?? "receivable",
    customer_id: body.kind === "payable" ? null : body.customer_id,
    supplier_id: body.kind === "payable" ? body.supplier_id : null,
    issue_date: body.issue_date ?? today(),
    due_date: body.due_date ?? null,
    notes: body.notes ?? null,
    items,
    subtotal_paise: items.reduce((s, i) => s + i.line_total_paise - i.tax_paise, 0),
    tax_paise: items.reduce((s, i) => s + i.tax_paise, 0),
    total_paise: total,
    outstanding_paise: total,
  });
  db().invoices.unshift(invoice);
  audit("invoice.created", "invoice", invoice.id);
  return detail(invoice);
});
route("GET", "/organizations/{org}/invoices/{id}", (p) => detail(find(db().invoices, p.id, "Invoice")));
route("POST", "/organizations/{org}/invoices/{id}/issue", (p) => {
  const invoice = find(db().invoices, p.id, "Invoice");
  if (invoice.status !== "draft") throw new HttpError(409, "Only draft invoices can be issued");
  invoice.status = "issued";
  invoice.issued_at = new Date().toISOString();
  recompute(invoice);
  audit("invoice.issued", "invoice", invoice.id);
  return detail(invoice);
});
route("POST", "/organizations/{org}/invoices/{id}/void", (p, _, body) => {
  const invoice = find(db().invoices, p.id, "Invoice");
  if (invoice.paid_paise > 0) throw new HttpError(409, "This invoice has payments, so it can't be cancelled.");
  invoice.status = "void";
  invoice.voided_at = new Date().toISOString();
  invoice.void_reason = String(body.reason ?? "");
  recompute(invoice);
  audit("invoice.voided", "invoice", invoice.id);
  return detail(invoice);
});
route("GET", "/organizations/{org}/invoices/{id}/payments", (p) => db().payments.filter((x) => x.allocations.some((a) => a.invoice_id === p.id)));
route("GET", "/organizations/{org}/invoices/{id}/payment-links", (p) => db().links.filter((l) => l.invoice_id === p.id).reverse());
route("POST", "/organizations/{org}/invoices/{id}/payment-link", (p, _, body) => {
  const invoice = find(db().invoices, p.id, "Invoice");
  if (invoice.status !== "issued") throw new HttpError(409, "Issue the invoice before creating a payment link");
  if (invoice.payment_status === "paid") throw new HttpError(409, "Invoice is already paid");
  const active = db().links.find((l) => l.invoice_id === invoice.id && ["created", "partially_paid"].includes(l.status));
  if (active) return { link: active, created: false };
  const link = makeLink(invoice, Boolean(body.accept_partial));
  db().links.push(link);
  audit("payment_link.created", "payment_link", link.id);
  return { link, created: true };
});
route("POST", "/organizations/{org}/invoices/{id}/portal-tokens", (p) => {
  const invoice = find(db().invoices, p.id, "Invoice");
  const token = uid("tok").replace(/-/g, "");
  return { id: uid("ptok"), organization_id: ORG_ID, customer_id: invoice.customer_id, invoice_id: invoice.id, expires_at: at(14), revoked_at: null, last_used_at: null, created_by: db().user.id, created_at: new Date().toISOString(), token, url: `${location.origin}/portal#token=${token}` };
});

/** Demo only: simulate the customer paying on Razorpay's Test Mode page. */
route("POST", "/__demo/pay/{id}", (p, _, body) => {
  const invoice = find(db().invoices, p.id, "Invoice");
  const amount = Math.min(Number(body.amount_paise) || invoice.outstanding_paise, invoice.outstanding_paise);
  if (amount <= 0) throw new HttpError(409, "Invoice is already paid");
  const payment = makePayment(invoice, amount, 0, "upi");
  payment.captured_at = new Date().toISOString();
  const link = db().links.find((l) => l.invoice_id === invoice.id && ["created", "partially_paid"].includes(l.status));
  payment.payment_link_id = link?.id ?? null;
  db().payments.unshift(payment);
  recompute(invoice);
  if (link) {
    link.amount_paid_paise += amount;
    link.status = invoice.payment_status === "paid" ? "paid" : "partially_paid";
  }
  const latest = [...db().balances].sort((a, b) => (a.as_of < b.as_of ? 1 : -1))[0];
  db().balances.push({ ...latest, id: uid("bal"), as_of: new Date().toISOString(), balance_paise: latest.balance_paise + amount, source: "gateway_settlement" });
  audit("payment.captured", "payment", payment.id, { amount_paise: amount, source: "demo webhook" });
  return payment;
});

route("GET", "/organizations/{org}/payments", (_, q) => {
  let list = db().payments;
  if (q.get("status")) list = list.filter((p) => p.status === q.get("status"));
  return page(list);
});

route("GET", "/organizations/{org}/finance/dashboard", () => {
  const receivables = db().invoices.filter((i) => i.kind === "receivable" && i.status === "issued" && i.outstanding_paise > 0);
  const payables = db().invoices.filter((i) => i.kind === "payable" && i.status === "issued" && i.outstanding_paise > 0);
  const overdue = receivables.filter((i) => i.is_overdue);
  const partial = receivables.filter((i) => i.payment_status === "partially_paid");
  const names = new Map(db().customers.map((c) => [c.id, c.name]));
  const until = isoDate(addDays(new Date(), 30));
  const upcoming = db()
    .obligations.filter((o) => o.status === "planned" && o.due_date <= until)
    .map((o) => ({ label: o.description, category: o.category, due_date: o.due_date, projected_date: o.due_date, amount_paise: o.amount_paise, is_overdue: o.due_date < today(), counterparty: null }));
  const opening = openingBalance();
  const tasks = [
    ...overdue
      .sort((a, b) => b.outstanding_paise - a.outstanding_paise)
      .map((i) => {
        const days = differenceInCalendarDays(new Date(), parseISO(i.due_date as string));
        return { priority: days > 30 ? "high" : "medium", type: "follow_up_overdue", title: `Follow up overdue invoice ${i.number}`, detail: `${names.get(i.customer_id ?? "")}, ${days} days overdue`, amount_paise: i.outstanding_paise, link: { invoice_id: i.id } };
      }),
    ...db().disputes.filter((d) => !["resolved", "rejected"].includes(d.dispute.status)).map((d) => ({
      priority: d.dispute.priority, type: "resolve_dispute", title: `Resolve dispute on ${db().invoices.find((i) => i.id === d.dispute.invoice_id)?.number}`, detail: d.dispute.category.replace(/_/g, " "), amount_paise: d.dispute.disputed_amount_paise, link: { dispute_id: d.dispute.id },
    })),
  ];
  const unmatched = db().bank.filter((b) => ["unmatched", "recommended", "partially_matched"].includes(b.status));
  if (unmatched.length) {
    tasks.push({ priority: "medium", type: "reconcile_bank", title: `Reconcile ${unmatched.length} unmatched bank transactions`, detail: "Unmatched credits may be unrecorded customer payments.", amount_paise: unmatched.reduce((s, b) => s + b.amount_paise, 0), link: { endpoint: "reconciliation" } as never });
  }
  return {
    generated_at: new Date().toISOString(),
    as_of_date: today(),
    cash: {
      bank: { kind: "bank", amount_paise: opening, available: db().balances.length > 0, as_of: db().balances.at(-1)?.as_of ?? null },
      physical_cash: { kind: "physical_cash", amount_paise: 0, available: false, as_of: null },
      confirmed_cash_paise: opening,
    },
    receivables: {
      outstanding_paise: receivables.reduce((s, i) => s + i.outstanding_paise, 0),
      invoice_count: receivables.length,
      overdue_paise: overdue.reduce((s, i) => s + i.outstanding_paise, 0),
      overdue_count: overdue.length,
      partially_paid_paise: partial.reduce((s, i) => s + i.outstanding_paise, 0),
      partially_paid_count: partial.length,
    },
    payables: {
      outstanding_paise: payables.reduce((s, i) => s + i.outstanding_paise, 0),
      invoice_count: payables.length,
      overdue_paise: payables.filter((i) => i.is_overdue).reduce((s, i) => s + i.outstanding_paise, 0),
      planned_obligation_count: db().obligations.filter((o) => o.status === "planned").length,
    },
    overdue_invoices: overdue.map((i) => ({ invoice_id: i.id, invoice_number: i.number, party_name: names.get(i.customer_id ?? "") ?? null, due_date: i.due_date, outstanding_paise: i.outstanding_paise, days_past_due: differenceInCalendarDays(new Date(), parseISO(i.due_date as string)) })),
    upcoming_obligations: { count: upcoming.length, total_paise: upcoming.reduce((s, o) => s + o.amount_paise, 0), items: upcoming },
    unresolved_disputes: { count: db().disputes.filter((d) => !["resolved", "rejected"].includes(d.dispute.status)).length, disputed_amount_paise: db().disputes.reduce((s, d) => s + (d.dispute.disputed_amount_paise ?? 0), 0) },
    unmatched_bank_transactions: { count: unmatched.length, credits_paise: unmatched.reduce((s, b) => s + b.amount_paise, 0) },
    action_items: tasks,
    warnings: [],
  };
});
route("GET", "/organizations/{org}/finance/cash-flow", (_, q) => project(Number(q.get("horizon_days") ?? 30)));
route("GET", "/organizations/{org}/finance/cash-balances", () => page([...db().balances].sort((a, b) => (a.as_of < b.as_of ? 1 : -1))));
route("POST", "/organizations/{org}/finance/cash-balances", (_, __, body) => {
  const balance = { ...db().balances[0], id: uid("bal"), ...(body as object), created_at: new Date().toISOString() } as DemoState["balances"][number];
  db().balances.push(balance);
  audit("cash_balance.recorded", "cash_balance", balance.id);
  return balance;
});
route("POST", "/organizations/{org}/finance/simulations", (_, __, body) => {
  const horizon = Number(body.horizon_days ?? 90);
  const start = today();
  const opening = openingBalance();
  const flows = baseFlows("expected", start, horizon);
  const simulated = flows.map((f) => ({ ...f }));
  for (const adj of (body.adjustments as Json[]) ?? []) {
    const type = adj.type as string;
    if (type === "equipment_purchase" || type === "unexpected_expense") {
      simulated.push({ date: String(adj.date), amount: -Number(adj.amount_paise), certainty: "committed" });
    } else if (type === "additional_employee") {
      for (let m = 0; m < Number(adj.months ?? 12); m++) {
        simulated.push({ date: isoDate(addMonths(parseISO(String(adj.start_date)), m)), amount: -Number(adj.monthly_cost_paise), certainty: "committed" });
      }
    } else if (type === "delayed_customer_payment") {
      for (const flow of simulated) {
        const invoice = db().invoices.find((i) => i.id === flow.invoiceId);
        if (flow.invoiceId && (flow.invoiceId === adj.invoice_id || invoice?.customer_id === adj.customer_id)) {
          flow.date = isoDate(addDays(parseISO(flow.date), Number(adj.delay_days)));
        }
      }
    } else if (type === "invoice_financing") {
      const invoice = find(db().invoices, String(adj.invoice_id), "Invoice");
      const advance = Math.round(invoice.outstanding_paise * 0.8);
      simulated.push({ date: String(adj.disbursal_date ?? start), amount: advance, certainty: "expected" });
      const idx = simulated.findIndex((f) => f.invoiceId === invoice.id);
      if (idx >= 0) simulated[idx] = { ...simulated[idx], amount: simulated[idx].amount - advance - Math.round(advance * 0.02) };
    }
  }
  const base = run(flows, start, horizon, opening);
  const sim = run(simulated, start, horizon, opening);
  return {
    persisted: false,
    scenario: "expected",
    horizon_days: horizon,
    start_date: start,
    adjustments_applied: body.adjustments,
    baseline: base,
    simulated: sim,
    difference: { closing_balance_paise: sim.closing_balance_paise - base.closing_balance_paise, lowest_balance_paise: sim.lowest_balance_paise - base.lowest_balance_paise },
    warnings: [],
    disclaimer: "What-if simulation on demo data. Nothing is saved or changed.",
  };
});
route("GET", "/organizations/{org}/finance/obligations", () => page(db().obligations.filter((o) => o.status === "planned")));
route("POST", "/organizations/{org}/finance/obligations", (_, __, body) => {
  const obligation = { ...db().obligations[0], id: uid("obl"), recurrence: "none", ...(body as object), status: "planned", created_at: new Date().toISOString() } as DemoState["obligations"][number];
  db().obligations.push(obligation);
  audit("obligation.created", "obligation", obligation.id);
  return { obligation, warnings: [] };
});
route("POST", "/organizations/{org}/finance/obligations/{id}/mark-paid", (p) => {
  const obligation = find(db().obligations, p.id, "Obligation");
  obligation.status = "paid";
  obligation.paid_at = new Date().toISOString();
  audit("obligation.paid", "obligation", obligation.id);
  return { obligation, warnings: [] };
});

route("GET", "/organizations/{org}/disputes", () => page(db().disputes.map((d) => d.dispute)));
route("GET", "/organizations/{org}/disputes/{id}", (p) => {
  const dispute = db().disputes.find((d) => d.dispute.id === p.id);
  if (!dispute) throw new HttpError(404, "Dispute not found");
  return dispute;
});
const withDispute = (id: string) => {
  const dispute = db().disputes.find((d) => d.dispute.id === id);
  if (!dispute) throw new HttpError(404, "Dispute not found");
  dispute.dispute.last_activity_at = new Date().toISOString();
  return dispute;
};
route("POST", "/organizations/{org}/disputes/{id}/messages", (p, _, body) => {
  const dispute = withDispute(p.id);
  const message = { id: uid("msg"), dispute_id: p.id, sender_type: "staff" as const, body: String(body.body), document_id: null, author_user_id: db().user.id, created_at: new Date().toISOString() };
  dispute.messages.push(message);
  audit("dispute.message_added", "dispute", p.id);
  return message;
});
route("POST", "/organizations/{org}/disputes/{id}/request-information", (p, _, body) => {
  const dispute = withDispute(p.id);
  dispute.dispute.status = "awaiting_customer";
  dispute.messages.push({ id: uid("msg"), dispute_id: p.id, sender_type: "staff", body: String(body.body), document_id: null, author_user_id: db().user.id, created_at: new Date().toISOString() });
  return dispute.dispute;
});
route("POST", "/organizations/{org}/disputes/{id}/review", (p) => {
  const dispute = withDispute(p.id);
  dispute.dispute.status = "reviewing";
  return dispute.dispute;
});
route("POST", "/organizations/{org}/disputes/{id}/resolve", (p, _, body) => {
  const dispute = withDispute(p.id);
  dispute.dispute.status = body.resolution as "resolved" | "rejected";
  dispute.dispute.resolution_reason = String(body.reason);
  dispute.dispute.resolved_at = new Date().toISOString();
  const invoice = db().invoices.find((i) => i.id === dispute.dispute.invoice_id);
  if (invoice) invoice.dispute_status = body.resolution as "resolved";
  audit("dispute.resolved", "dispute", p.id);
  return dispute.dispute;
});

route("GET", "/organizations/{org}/notifications", () => page(db().notifications));
route("POST", "/organizations/{org}/notifications/{id}/read", (p) => {
  const note = find(db().notifications, p.id, "Notification");
  note.read_at = new Date().toISOString();
  return note;
});

route("GET", "/organizations/{org}/reconciliation/engine-status", () => ({
  reconciliation_model: { configured: true, available: true, reason: null, model_version: "cashbridge-ml-xgboost-0.1.0", calibration_verified: false, fallback_engine: "rule-based-v1" },
  document_extractor: { configured: true, available: true, reason: null, extractor: "cashbridge-ml-extractor", version: "0.1.0", manual_entry_supported: true },
  duplicate_detector: { configured: true, available: true, reason: null, fallback_engine: "baseline", similarity_backend: "rapidfuzz" },
}));
route("GET", "/organizations/{org}/bank-transactions", () =>
  page(db().bank.filter((b) => ["unmatched", "recommended", "partially_matched"].includes(b.status))),
);
route("GET", "/organizations/{org}/bank-transactions/{id}", (p) => {
  const transaction = find(db().bank, p.id, "Bank transaction");
  return {
    transaction,
    remaining_paise: ["confirmed", "ignored"].includes(transaction.status) ? 0 : transaction.amount_paise,
    payment_id: null,
    latest_recommendation: db().recommendations.find((r) => r.transaction_id === p.id && r.status === "active") ?? null,
    decisions: [],
  };
});
route("POST", "/organizations/{org}/bank-transactions/{id}/confirm", (p, _, body) => {
  const transaction = find(db().bank, p.id, "Bank transaction");
  const allocations = body.allocations as { invoice_id: string; amount_paise: number }[];
  const first = find(db().invoices, allocations[0].invoice_id, "Invoice");
  const payment = makePayment(first, transaction.amount_paise, 0, "bank");
  payment.verification_source = "bank_statement";
  payment.allocations = allocations.map((a) => ({ id: uid("alloc"), invoice_id: a.invoice_id, amount_paise: a.amount_paise, status: "active", created_at: new Date().toISOString() }));
  db().payments.unshift(payment);
  allocations.forEach((a) => recompute(find(db().invoices, a.invoice_id)));
  transaction.status = "confirmed";
  db().recommendations.filter((r) => r.transaction_id === p.id).forEach((r) => (r.status = "accepted"));
  audit("reconciliation.confirmed", "bank_transaction", p.id, { recommendation_id: body.recommendation_id ?? null, approved_by_human: true });
  return { transaction, payment_id: payment.id, decision: { id: uid("dec") }, unapplied_paise: 0 };
});
route("POST", "/organizations/{org}/bank-transactions/{id}/reject-recommendation", (p, _, body) => {
  const transaction = find(db().bank, p.id, "Bank transaction");
  transaction.status = "unmatched";
  transaction.review_note = String(body.reason);
  db().recommendations.filter((r) => r.transaction_id === p.id).forEach((r) => (r.status = "rejected"));
  audit("reconciliation.recommendation_rejected", "bank_transaction", p.id, { reason: body.reason });
  return { id: uid("dec"), action: "rejected" };
});
route("POST", "/organizations/{org}/bank-transactions/{id}/no-match", (p, _, body) => {
  const transaction = find(db().bank, p.id, "Bank transaction");
  transaction.status = "ignored";
  audit("reconciliation.no_match", "bank_transaction", p.id, { reason: body.reason });
  return { id: uid("dec"), action: "no_match" };
});
