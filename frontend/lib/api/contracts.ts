/**
 * Runtime schemas for the backend endpoints that OpenAPI leaves untyped
 * (finance/dashboard, finance/cash-flow, finance/simulations return plain dicts).
 * Only the fields the UI reads are listed; unknown fields pass through. Parsing at the
 * boundary means a backend change shows up as a clear error instead of a broken screen.
 * When those routes gain response models, delete this file and use lib/api/schema.d.ts.
 */
import { z } from "zod";

const paise = z.number().int();
const day = z.string();

const position = z.looseObject({ amount_paise: paise, available: z.boolean(), as_of: z.string().nullable() });

export const actionItem = z.looseObject({
  priority: z.enum(["urgent", "high", "medium", "low"]),
  type: z.string(),
  title: z.string(),
  detail: z.string().nullable().optional(),
  amount_paise: paise.nullable().optional(),
  link: z.record(z.string(), z.unknown()).nullable().optional(),
});

const openInvoice = z.looseObject({
  invoice_id: z.string(),
  invoice_number: z.string(),
  party_name: z.string().nullable(),
  due_date: day.nullable(),
  outstanding_paise: paise,
  days_past_due: z.number().int(),
});

export const dashboardSchema = z.looseObject({
  as_of_date: day,
  cash: z.looseObject({ bank: position, physical_cash: position, confirmed_cash_paise: paise }),
  receivables: z.looseObject({
    outstanding_paise: paise,
    invoice_count: z.number().int(),
    overdue_paise: paise,
    overdue_count: z.number().int(),
    partially_paid_paise: paise,
    partially_paid_count: z.number().int(),
  }),
  payables: z.looseObject({
    outstanding_paise: paise,
    invoice_count: z.number().int(),
    overdue_paise: paise,
    planned_obligation_count: z.number().int(),
  }),
  overdue_invoices: z.array(openInvoice),
  upcoming_obligations: z.looseObject({
    count: z.number().int(),
    total_paise: paise,
    items: z.array(
      z.looseObject({
        label: z.string(),
        category: z.string(),
        due_date: day.nullable(),
        projected_date: day,
        amount_paise: paise,
        is_overdue: z.boolean(),
        counterparty: z.string().nullable().optional(),
      }),
    ),
  }),
  unresolved_disputes: z.looseObject({ count: z.number().int(), disputed_amount_paise: paise }),
  unmatched_bank_transactions: z.looseObject({ count: z.number().int(), credits_paise: paise }),
  action_items: z.array(actionItem),
  warnings: z.array(z.string()),
});

export const timelineRow = z.looseObject({
  date: day,
  closing_paise: paise,
  confirmed_closing_paise: paise,
  inflow_paise: paise,
  outflow_paise: paise,
  expected_in_paise: paise,
  committed_in_paise: paise,
  settlements_in_paise: paise,
});

export const scenarioResult = z.looseObject({
  start_date: day,
  end_date: day,
  opening_balance_paise: paise,
  closing_balance_paise: paise,
  lowest_balance_paise: paise,
  lowest_balance_date: day,
  earliest_shortage_date: day.nullable(),
  total_inflow_paise: paise,
  total_outflow_paise: paise,
  timeline: z.array(timelineRow),
});

export const cashFlowSchema = z.looseObject({
  start_date: day,
  horizon_days: z.number().int(),
  starting_cash: z.looseObject({ confirmed_paise: paise, verified: z.boolean() }),
  scenarios: z.record(z.string(), scenarioResult),
  warnings: z.array(z.string()),
  disclaimer: z.string(),
});

export const simulationSchema = z.looseObject({
  start_date: day,
  horizon_days: z.number().int(),
  baseline: scenarioResult,
  simulated: scenarioResult,
  difference: z.looseObject({ closing_balance_paise: paise, lowest_balance_paise: paise }),
  warnings: z.array(z.string()),
  disclaimer: z.string(),
});

export type Dashboard = z.infer<typeof dashboardSchema>;
export type ActionItem = z.infer<typeof actionItem>;
export type CashFlow = z.infer<typeof cashFlowSchema>;
export type ScenarioResult = z.infer<typeof scenarioResult>;
export type TimelineRow = z.infer<typeof timelineRow>;
export type Simulation = z.infer<typeof simulationSchema>;

export function parseContract<T>(schema: z.ZodType<T>, data: unknown, name: string): T {
  const result = schema.safeParse(data);
  if (!result.success) {
    console.error(`Unexpected ${name} response`, result.error.issues.slice(0, 3));
    throw new Error(`The server sent ${name} data in an unexpected format. Refresh, or contact support if it continues.`);
  }
  return result.data;
}
