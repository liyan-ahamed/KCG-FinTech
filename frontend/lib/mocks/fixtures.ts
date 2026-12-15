/**
 * Fictional sample business for demo mode. Every name and amount is made up; dates are
 * relative to today so the demo always looks current. Shapes follow the generated API types.
 */
import { addDays, formatISO } from "date-fns";

import type {
  AuditLog,
  BankTransaction,
  CashBalance,
  Customer,
  DisputeDetail,
  Invoice,
  Notification,
  Obligation,
  Organization,
  Payment,
  PaymentLink,
  Recommendation,
  Supplier,
  User,
} from "@/lib/api/types";
import { isoDate } from "@/lib/format";

export const ORG_ID = "00000000-0000-4000-8000-000000000001";
const NOW = () => new Date();
export const day = (offset: number) => isoDate(addDays(NOW(), offset));
export const at = (offset: number, hour = 11) => {
  const date = addDays(NOW(), offset);
  date.setHours(hour, 15, 0, 0);
  return formatISO(date);
};

let counter = 0;
export function uid(prefix = "d"): string {
  counter += 1;
  const n = counter.toString(16).padStart(12, "0");
  const p = Array.from(prefix)
    .map((c) => c.charCodeAt(0).toString(16))
    .join("")
    .padEnd(8, "0")
    .slice(0, 8);
  return `${p}-0000-4000-8000-${n}`;
}

export interface DemoState {
  user: User;
  org: Organization;
  customers: Customer[];
  suppliers: Supplier[];
  invoices: (Invoice & { items: InvoiceItemRow[] })[];
  payments: Payment[];
  links: PaymentLink[];
  obligations: Obligation[];
  disputes: DisputeDetail[];
  notifications: Notification[];
  audit: AuditLog[];
  balances: CashBalance[];
  bank: BankTransaction[];
  recommendations: Recommendation[];
}

export interface InvoiceItemRow {
  id: string;
  description: string;
  quantity: number;
  unit_price_paise: number;
  discount_paise: number;
  tax_rate_bps: number;
  tax_paise: number;
  line_total_paise: number;
  position: number;
}

const L = 100_000_00; // ₹1 lakh in paise

function party(name: string, extra: Partial<Customer> = {}): Customer {
  return {
    id: uid("cust"),
    organization_id: ORG_ID,
    name,
    email: `${name.toLowerCase().replace(/[^a-z]+/g, ".")}@example.com`,
    phone: "+91 98765 43210",
    external_ref: null,
    address: null,
    gstin: null,
    archived_at: null,
    created_at: at(-200),
    updated_at: at(-30),
    ...extra,
  };
}

export function makeItem(description: string, quantity: number, unit: number, taxBps = 1800, position = 0): InvoiceItemRow {
  const taxable = quantity * unit;
  const tax = Math.round((taxable * taxBps) / 10_000);
  return {
    id: uid("item"),
    description,
    quantity,
    unit_price_paise: unit,
    discount_paise: 0,
    tax_rate_bps: taxBps,
    tax_paise: tax,
    line_total_paise: taxable + tax,
    position,
  };
}

interface InvoiceSeed {
  number: string;
  party: string;
  kind?: "receivable" | "payable";
  issue: number;
  due: number;
  total: number;
  paid?: number;
  status?: "draft" | "issued" | "void";
  dispute?: "none" | "open" | "reviewing" | "resolved";
  item: string;
}

export function makeInvoice(seed: InvoiceSeed, partyId: string): Invoice & { items: InvoiceItemRow[] } {
  const subtotal = Math.round(seed.total / 1.18);
  // Keep the seeded round total exactly: tax absorbs the rounding of the back-calculated subtotal.
  const items = [{ ...makeItem(seed.item, 1, subtotal, 1800), tax_paise: seed.total - subtotal, line_total_paise: seed.total }];
  const total = seed.total;
  const paid = Math.min(seed.paid ?? 0, total);
  const status = seed.status ?? "issued";
  const outstanding = total - paid;
  const dueDate = day(seed.due);
  return {
    id: uid("inv"),
    organization_id: ORG_ID,
    kind: seed.kind ?? "receivable",
    customer_id: seed.kind === "payable" ? null : partyId,
    supplier_id: seed.kind === "payable" ? partyId : null,
    number: seed.number,
    issue_date: day(seed.issue),
    issued_at: status === "draft" ? null : at(seed.issue),
    due_date: dueDate,
    status,
    payment_status: paid === 0 ? "unpaid" : outstanding === 0 ? "paid" : "partially_paid",
    dispute_status: seed.dispute ?? "none",
    is_overdue: status === "issued" && outstanding > 0 && seed.due < 0,
    subtotal_paise: items[0].line_total_paise - items[0].tax_paise,
    discount_paise: 0,
    tax_paise: items[0].tax_paise,
    total_paise: total,
    adjustments_paise: 0,
    paid_paise: paid,
    outstanding_paise: outstanding,
    currency: "INR",
    notes: null,
    voided_at: null,
    void_reason: null,
    created_at: at(seed.issue),
    updated_at: at(Math.min(0, seed.issue + 3)),
    items,
  };
}

export function seed(): DemoState {
  counter = 0;
  const user: User = {
    id: uid("user"),
    email: "demo-owner@cashbridge.example",
    full_name: "Asha Rao",
    is_active: true,
    created_at: at(-300),
  };
  const org: Organization = {
    id: ORG_ID,
    name: "Saffron Lane Traders (Demo)",
    slug: "saffron-lane-demo",
    is_demo: true,
    role: "owner",
    created_at: at(-300),
  };
  const names = [
    "Mehta Traders",
    "Kaveri Works",
    "Blue Lotus Retail",
    "Nilgiri Foods",
    "Sundaram Textiles",
    "Arora Hardware",
    "Coastal Spices Co",
    "Greenleaf Pharma",
  ];
  const customers = names.map((n) => party(n));
  const byName = new Map(customers.map((c) => [c.name, c.id]));
  const suppliers: Supplier[] = ["Riverbend Packaging", "Deccan Steel Supply", "Konkan Logistics"].map((n) => party(n));
  const supplierByName = new Map(suppliers.map((s) => [s.name, s.id]));

  const seeds: InvoiceSeed[] = [
    { number: "INV-2026-101", party: "Mehta Traders", issue: -40, due: -10, total: 2 * L, paid: 50_000_00, item: "Stainless cookware, 120 sets" },
    { number: "INV-2026-102", party: "Kaveri Works", issue: -55, due: -25, total: 1.5 * L, item: "Copper fittings" },
    { number: "INV-2026-103", party: "Blue Lotus Retail", issue: -20, due: 10, total: 85_000_00, item: "Dinner sets, retail packs" },
    { number: "INV-2026-104", party: "Nilgiri Foods", issue: -15, due: 15, total: 1.2 * L, item: "Industrial kettles" },
    { number: "INV-2026-105", party: "Sundaram Textiles", issue: -70, due: -40, total: 64_000_00, dispute: "open", item: "Canteen equipment" },
    { number: "INV-2026-106", party: "Arora Hardware", issue: -10, due: 20, total: 2.4 * L, item: "Pressure cookers, 300 units" },
    { number: "INV-2026-107", party: "Coastal Spices Co", issue: -5, due: 25, total: 46_000_00, item: "Storage containers" },
    { number: "INV-2026-108", party: "Greenleaf Pharma", issue: -35, due: -5, total: 1.1 * L, paid: 30_000_00, item: "Lab glassware" },
    { number: "INV-2026-109", party: "Kaveri Works", issue: -2, due: 28, total: 95_000_00, item: "Brass valves" },
    { number: "INV-2026-095", party: "Mehta Traders", issue: -90, due: -60, total: 1.8 * L, paid: 1.8 * L * 1, item: "Kitchen ranges" },
    { number: "INV-2026-096", party: "Nilgiri Foods", issue: -80, due: -50, total: 70_000_00, paid: 70_000_00, item: "Steam trays" },
    { number: "INV-2026-097", party: "Blue Lotus Retail", issue: -75, due: -45, total: 52_000_00, paid: 52_000_00, item: "Gift boxes" },
    { number: "INV-2026-098", party: "Kaveri Works", issue: -85, due: -55, total: 1.3 * L, paid: 1.3 * L, item: "Copper pipes" },
    { number: "INV-2026-099", party: "Arora Hardware", issue: -60, due: -30, total: 90_000_00, paid: 90_000_00, item: "Tawa sets" },
    { number: "INV-2026-110", party: "Coastal Spices Co", issue: 0, due: 30, total: 38_000_00, status: "draft", item: "Spice jars" },
  ];
  const invoices = seeds.map((s) => makeInvoice(s, byName.get(s.party) as string));
  const payableSeeds: InvoiceSeed[] = [
    { number: "RP-8841", party: "Riverbend Packaging", kind: "payable", issue: -20, due: 5, total: 1.4 * L, item: "Corrugated cartons" },
    { number: "DS-2290", party: "Deccan Steel Supply", kind: "payable", issue: -30, due: -3, total: 3.2 * L, item: "Steel sheet, 2 t" },
    { number: "KL-0412", party: "Konkan Logistics", kind: "payable", issue: -8, due: 22, total: 48_000_00, item: "Freight, November" },
  ];
  invoices.push(...payableSeeds.map((s) => makeInvoice(s, supplierByName.get(s.party) as string)));

  // Verified payments for every paid/partly paid receivable; paid ones land a few days late.
  const payments: Payment[] = [];
  const lateBy: Record<string, number> = {
    "Mehta Traders": 12,
    "Kaveri Works": 18,
    "Nilgiri Foods": 2,
    "Blue Lotus Retail": 0,
    "Arora Hardware": 4,
    "Greenleaf Pharma": 9,
  };
  for (const invoice of invoices) {
    if (invoice.kind !== "receivable" || invoice.paid_paise === 0) continue;
    const name = customers.find((c) => c.id === invoice.customer_id)?.name ?? "";
    const dueOffset = Math.round((new Date(invoice.due_date as string).getTime() - NOW().getTime()) / 86_400_000);
    const paidOffset = Math.min(-1, dueOffset + (lateBy[name] ?? 3));
    payments.push(makePayment(invoice, invoice.paid_paise, paidOffset, payments.length % 2 ? "upi" : "bank"));
  }

  const links: PaymentLink[] = invoices
    .filter((i) => ["INV-2026-101", "INV-2026-108", "INV-2026-103"].includes(i.number))
    .map((i) => makeLink(i, true));

  const obligation = (description: string, category: string, dueOffset: number, amount: number, recurrence = "monthly"): Obligation => ({
    id: uid("obl"),
    description,
    category,
    due_date: day(dueOffset),
    amount_paise: amount,
    status: "planned",
    supplier_id: null,
    invoice_id: null,
    reference: null,
    recurrence,
    recurrence_end_date: null,
    is_deferrable: category === "rent",
    max_deferral_days: category === "rent" ? 7 : 0,
    notes: null,
    paid_at: null,
    cancelled_at: null,
    created_by: user.id,
    created_at: at(-60),
    updated_at: at(-60),
    currency: "INR",
  });
  const obligations = [
    obligation("Salaries", "payroll", 16, 4.2 * L),
    obligation("Warehouse rent", "rent", 6, 85_000_00),
    obligation("GST payment", "tax", 20, 1.1 * L),
    obligation("Equipment loan EMI", "loan_repayment", 9, 62_000_00),
  ];

  const disputeInvoice = invoices.find((i) => i.number === "INV-2026-105") as Invoice;
  const disputeId = uid("disp");
  const disputes: DisputeDetail[] = [
    {
      dispute: {
        id: disputeId,
        organization_id: ORG_ID,
        invoice_id: disputeInvoice.id,
        customer_id: disputeInvoice.customer_id as string,
        reason: "Two of the eight canteen units arrived with dented lids.",
        status: "open",
        category: "quality_issue",
        priority: "high",
        raised_by_type: "customer",
        disputed_amount_paise: 16_000_00,
        expected_payment_date: null,
        resolution_reason: null,
        resolved_at: null,
        resolved_by: null,
        last_activity_at: at(-3),
        assigned_to: null,
        assigned_at: null,
        created_at: at(-12),
      },
      messages: [
        { id: uid("msg"), dispute_id: disputeId, sender_type: "customer", body: "Two of the eight canteen units arrived with dented lids. We'll pay for six now.", document_id: null, author_user_id: null, created_at: at(-12) },
        { id: uid("msg"), dispute_id: disputeId, sender_type: "staff", body: "Sorry about that. Could you share photos of the lids? We'll send replacements this week.", document_id: null, author_user_id: user.id, created_at: at(-10) },
        { id: uid("msg"), dispute_id: disputeId, sender_type: "customer", body: "Photos uploaded to the portal.", document_id: null, author_user_id: null, created_at: at(-3) },
      ],
      document_requests: [],
      documents: [],
    },
  ];

  const notifications: Notification[] = [
    note("invoice_overdue", "INV-2026-102 is 25 days overdue", "Kaveri Works owes ₹1,50,000.", -1),
    note("dispute_update", "New message on INV-2026-105", "Sundaram Textiles uploaded photos.", -3),
    note("invoice_upcoming", "INV-2026-103 is due in 10 days", "Blue Lotus Retail, ₹85,000.", -2, true),
  ];

  // Verified bank balances: the last few weeks, ending yesterday.
  const balances: CashBalance[] = [-42, -35, -28, -21, -14, -7, -1].map((offset, i) => ({
    id: uid("bal"),
    kind: "bank",
    account_label: "Current account ••4521",
    balance_paise: [9.4, 8.1, 8.9, 7.2, 7.8, 6.6, 6.85][i] * L,
    as_of: at(offset, 18),
    source: "bank_statement",
    note: null,
    statement_import_id: null,
    recorded_by: user.id,
    created_at: at(offset, 19),
  }));

  // Two bank credits waiting for review; the ML engine has proposed matches.
  const importId = uid("imp");
  const bank: BankTransaction[] = [
    bankCredit(importId, "NEFT KAVERI WORKS INV-2026-102", 1.5 * L, -1),
    bankCredit(importId, "UPI/GREENLEAF PHARMA/PART PAYMENT", 40_000_00, -2),
  ];
  const kaveri = invoices.find((i) => i.number === "INV-2026-102") as Invoice;
  const greenleaf = invoices.find((i) => i.number === "INV-2026-108") as Invoice;
  const mehta = invoices.find((i) => i.number === "INV-2026-101") as Invoice;
  const recommendations: Recommendation[] = [
    recommendation(bank[0].id, [
      { invoice_ids: [kaveri.id], score: 0.97, factors: { reference: "Invoice number found in the bank narration", amount: "Exact outstanding amount", name_similarity: 0.94, model_score: 0.97 }, allocations: [{ invoice_id: kaveri.id, amount_paise: 1.5 * L }] },
    ]),
    recommendation(bank[1].id, [
      { invoice_ids: [greenleaf.id], score: 0.71, factors: { amount: "Possible partial payment", name_similarity: 0.91, model_score: 0.71 }, allocations: [{ invoice_id: greenleaf.id, amount_paise: 40_000_00 }] },
      { invoice_ids: [mehta.id], score: 0.18, factors: { amount: "Possible partial payment", name_similarity: 0.12, model_score: 0.18 }, allocations: [{ invoice_id: mehta.id, amount_paise: 40_000_00 }] },
    ]),
  ];
  bank[0].status = "recommended";
  bank[1].status = "recommended";

  const audit: AuditLog[] = [
    log(user.id, "invoice.issued", "invoice", invoices[0].id, -40),
    log(user.id, "payment_link.created", "payment_link", links[0].id, -39),
    log(null, "payment.captured", "payment", payments[0]?.id ?? uid(), -20),
    log(user.id, "dispute.message_added", "dispute", disputeId, -10),
    log(user.id, "reconciliation.recommended", "bank_transaction", bank[0].id, -1, { engine: "ml", model_version: "cashbridge-ml-xgboost-0.1.0" }),
  ].reverse();

  return { user, org, customers, suppliers, invoices, payments, links, obligations, disputes, notifications, audit, balances, bank, recommendations };

  function note(category: Notification["category"], title: string, body: string, offset: number, read = false): Notification {
    return { id: uid("note"), category, title, body, entity_type: null, entity_id: null, recipient_type: "organization", read_at: read ? at(offset + 1) : null, created_at: at(offset) };
  }
}

export function makePayment(invoice: Invoice, amount: number, offset: number, method = "upi"): Payment {
  const id = uid("pay");
  return {
    id,
    customer_id: invoice.customer_id,
    amount_paise: amount,
    refunded_paise: 0,
    unapplied_paise: 0,
    status: "confirmed",
    method,
    method_detail: method === "upi" ? "UPI" : "NEFT",
    provider: "razorpay",
    provider_payment_id: `pay_DEMO${id.slice(-8).toUpperCase()}`,
    payment_link_id: null,
    captured_at: at(offset, 14),
    verification_source: "webhook",
    settlement_status: "settled",
    counts_as_bank_cash: true,
    counts_as_physical_cash: false,
    requires_review: false,
    review_reason: null,
    allocations: [{ id: uid("alloc"), invoice_id: invoice.id, amount_paise: amount, status: "active", created_at: at(offset, 14) }],
    created_at: at(offset, 14),
    currency: "INR",
  };
}

export function makeLink(invoice: Invoice, acceptPartial: boolean): PaymentLink {
  const id = uid("link");
  return {
    id,
    invoice_id: invoice.id,
    purpose: "invoice",
    instalment_id: null,
    provider_link_id: `plink_DEMO${id.slice(-6)}`,
    url: `https://rzp.io/demo/${id.slice(-6)}`,
    status: "created",
    amount_paise: invoice.outstanding_paise,
    amount_paid_paise: 0,
    accept_partial: acceptPartial,
    expire_by: at(30),
    status_reason: null,
    created_at: at(-1),
    currency: "INR",
  };
}

function bankCredit(importId: string, description: string, amount: number, offset: number): BankTransaction {
  return {
    id: uid("btx"),
    import_id: importId,
    booked_at: at(offset, 10),
    amount_paise: amount,
    direction: "credit",
    description,
    reference: null,
    account_identifier: "XXXX4521",
    balance_paise: null,
    classification: "customer_receipt",
    status: "unmatched",
    row_number: null,
    review_note: null,
    created_at: at(offset, 12),
    currency: "INR",
  };
}

function recommendation(transactionId: string, candidates: Record<string, unknown>[]): Recommendation {
  return {
    id: uid("rec"),
    transaction_id: transactionId,
    engine: "ml",
    model_version: "cashbridge-ml-xgboost-0.1.0",
    fallback_reason: null,
    candidates,
    no_match: candidates.length === 0,
    scores_calibrated: false,
    requires_review: true,
    status: "active",
    created_at: at(-1, 12),
  };
}

export function log(actor: string | null, action: string, entityType: string, entityId: string, offset: number, after: Record<string, unknown> | null = null): AuditLog {
  return {
    id: uid("audit"),
    organization_id: ORG_ID,
    actor_id: actor,
    action,
    entity_type: entityType,
    entity_id: entityId,
    before: null,
    after,
    created_at: at(offset, 16),
  };
}
