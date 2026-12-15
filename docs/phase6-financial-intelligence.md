# Phase 6: Financial Intelligence and Working Capital Rescue

Backend only. All money is integer INR paise and every figure comes from stored records using
fixed rules. There are no ML predictions, nothing is hardcoded, and nothing is guessed.
CashBridge is **not a lender**. Financing features are clearly labelled simulations.

## Data model (migration `b6f1c0de6a01`, revises Phase 4 `4c2d9e7a1b30`)

| Table | Change |
|---|---|
| `cash_balance_snapshots` (new) | Verified bank balances (`bank_statement` or `manual_entry`) and cash counts (`cash_count` or `manual_entry`), each with a timestamped `as_of`. Unique per org, kind, account and time. |
| `financial_obligations` | Adds `category` (salary, rent, supplier, utility, loan_repayment, tax, other), optional `invoice_id` link to a payable invoice, `reference` (idempotency), `recurrence` (none, weekly, monthly) with an end date, `is_deferrable` and `max_deferral_days`, `paid_at`, `cancelled_at` and `created_by`. DB rules: salary, loan repayment and tax can never be deferrable. A payable invoice backs at most one live obligation. Linked obligations cannot recur. |
| `financing_requests` | Simulated lifecycle `draft → offers_generated → offer_selected → simulated_submitted → closed`, with `withdrawn` reachable from any active state. Adds eligibility and document-check snapshots and `selected_offer_id`. A partial unique index allows **one active request per invoice**. Legacy statuses are mapped (`simulated` becomes `offers_generated`, `cancelled` becomes `withdrawn`). |
| `simulated_financing_offers` | Adds the profile, rates in basis points (bps), tenor, interest, processing fee, net disbursal, effective annual cost, status and assumptions. |

No Phase 2 to 5 table is altered. Bank transactions, the cash ledger, payments, allocations and
agreements are only read.

## Endpoints

All endpoints are under `/api/v1/organizations/{org_id}/finance`. Organization membership is
checked in the database, and non-members get 404. Roles: **R** means every role, including
auditor. **F** means owner, admin and accountant.

| Method and path | Role | Purpose |
|---|---|---|
| `GET /dashboard?date_from&date_to&horizon_days&minimum_balance_paise` | R | Full dashboard (see below) |
| `GET /cash-position` | R | Bank, physical cash and unsettled gateway positions, each with sources and as-of dates |
| `POST /cash-balances`, `GET /cash-balances?kind` | F / R | Record and list verified balances |
| `POST /obligations`, `GET /obligations?status&category&due_from&due_to` | F / R | Create and list obligations |
| `GET`, `PATCH /obligations/{id}` | R / F | Read and edit a planned obligation |
| `POST /obligations/{id}/mark-paid`, `/cancel` | F | Mark paid (a recurring obligation advances to its next date) or cancel |
| `GET /cash-flow?horizon_days&scenario&minimum_balance_paise&include_events` | R | Dated projection for each scenario |
| `GET /cash-flow/assumptions` | R | Every scenario rule as data |
| `GET /rescue?horizon_days&scenario&minimum_balance_paise&discount_bps` | F | Working Capital Rescue options and combinations |
| `POST /simulations` | F | What-if simulator. Read-only, `persisted: false` |
| `GET /financing/candidates?include_ineligible`, `GET /financing/profiles` | R | Financeable invoices, document completeness and illustrative profiles |
| `POST /financing/requests`, `GET /financing/requests`, `GET /financing/requests/{id}` | F / R | Simulated requests with offers, comparison and `requires_attention` |
| `POST /financing/requests/{id}/offers`, `/select-offer`, `/submit-simulation`, `/withdraw`, `/close` | F | Simulated status tracking |
| `GET /reports/receivables-ageing`, `/payables-ageing` | R | Ageing buckets and per-party rows |
| `GET /reports/collections`, `/reconciliation` | R | Payment collection and reconciliation summaries |
| `GET /reports/cash-flow`, `/outstanding-invoices`, `/payment-commitments` | R | Cash flow, open invoices and instalment commitments |

Every report accepts `?format=csv`. CSV files carry integer `*_paise` columns plus an exact
`*_inr` column. Dates use the business timezone (Asia/Kolkata).

## Calculation methods

**Positions.** These rules prevent double counting:

- **Bank cash** is the latest verified bank snapshot plus imported bank transactions booked
  after it. Payments are never added on top, because bank, UPI and settled Razorpay money
  already appears on the statement. Bank transactions have no account field yet, so movements
  are attributed only when the organization tracks a single bank account. Otherwise only the
  snapshots are used, and a note in the response says so.
- **Physical cash** is the latest cash count, plus cash-ledger entries after it, plus confirmed
  cash payments after it that have no ledger entry of their own (any ledger row whose
  `source_id` is the payment ID; Phase 5 writes these as `cash_payment`). A cash deposit is a negative `cash_deposit` ledger entry, and the
  money then reaches bank cash through the statement.
- **Unsettled gateway funds** are confirmed Razorpay payments with
  `settlement_status='unsettled'`, net of refunds. Payments already matched to a bank
  transaction by a confirmed or corrected reconciliation decision are excluded. These funds
  are never counted as bank cash.
- Each position reports `available`, `as_of` (the latest data point), `sources` and per-account
  detail. When no balance has been recorded, the response says so and the projection starts
  from 0. It never estimates a balance.

**Receivables and payables.** Outstanding is total plus approved adjustments minus active
allocations, which is the Phase 2 rule. Ageing buckets are current, 1–30, 31–60, 61–90 and over
90 days past the due date.

**Projection.** The engine is in `app/services/finance/projection.py`.

1. Nominal events. Each receivable appears **once**: through its open instalments when an
   accepted agreement exists, otherwise through its due date. Unsettled gateway payments arrive
   at capture date plus 2 days. Planned obligations are outflows, with recurring ones expanded.
   Payable invoices are outflows unless an obligation is linked to them, in which case that
   obligation is used instead.
2. Scenario rules. Each cell shows the collection rate, then the delay. "Nominal" means the delay
   runs from the contractual date. "Today" means it runs from the projection start. Outflows are
   never reduced.

   | Category | Conservative | Expected | Optimistic |
   |---|---|---|---|
   | Gateway settlement | 100%, +2 d | 100%, on date | 100%, on date |
   | Agreed instalment | 100%, +7 d | 100%, on date | 100%, on date |
   | Missed instalment | 0% | 50%, today +14 d | 100%, today +7 d |
   | Invoice not yet due | 50%, +30 d | 100%, +7 d | 100%, on date |
   | Overdue invoice | 0% | 50%, today +30 d | 100%, today +14 d |
   | Disputed invoice | 0% | 0% | 50%, today +30 d |

   Receipts are rounded down to the paise. Costs and fees are rounded half up.
3. Timeline. Each day shows opening and closing balances and splits inflows into
   `settlements_in`, `committed_in`, `expected_in` and `simulated_in`. It also carries a
   separate `confirmed_closing`, which counts confirmed cash and settlements only. The summary
   gives the earliest shortage date (closing below `minimum_balance_paise`), the shortage amount,
   the lowest balance and its date, the maximum shortfall, totals by category and amounts beyond
   the horizon.

**Working Capital Rescue.** The engine is in `rescue.py`. Each option is evaluated by re-running
the same projection with the option applied. Options are considered up to the date of the lowest
balance. The option types are:

- Prioritising overdue receivables (full balance in 7 days).
- Collecting missed or partly paid agreed instalments (in 7 days).
- Following up on upcoming commitments (shown when the scenario assumes they will be late).
- Early-payment discounts on invoices not yet due (default 200 bps, maximum 500, paid within
  7 days).
- Rescheduling obligations explicitly marked deferrable, up to `max_deferral_days`.
- Simulated financing of eligible invoices with complete documents. This uses the cheapest
  illustrative profile, with disbursal in 5 days. When the customer later pays, the advance is
  repaid from that payment.

Each option returns:

- The related invoice or obligation.
- The amount recovered or deferred, and the cost.
- The expected date.
- Assumptions and risks.
- Before and after figures: lowest balance, earliest shortage and shortfall reduction.
- `automatically_executed: false`.

Combinations are `collections_only`, `collections_and_rescheduling`,
`collections_and_discounts`, `all_including_simulated_financing` and
`lowest_cost_to_close_gap`. The last one adds options in cost order until the shortage closes.
Within a combination, each invoice gets one strategy: the one with the larger shortfall
reduction.

**Simulated financing.** The logic is in `financing.py`.

- Prototype eligibility rules:
  - The invoice is a receivable, issued, with an outstanding balance.
  - It has no unresolved dispute and no active agreement.
  - It is at most 30 days overdue and due within 180 days.
  - The outstanding balance is at least Rs 10,000.
  - It has no other active simulated request.
- Required documents: issue date, due date, line items and at least one supporting document.
  Customer GSTIN and email are recommended.
- Illustrative profiles (advance, annual rate, processing fee):
  - A: 75%, 14%, 0.50%
  - B: 85%, 16.5%, 0.75%
  - C: 90%, 19.5%, 1.00%
- Offer calculation:
  - Advance = min(requested, outstanding × advance rate), rounded down.
  - Tenor = days to the due date + 15.
  - Interest = advance × rate × tenor / 365.
  - Interest and fee are both rounded half up and deducted upfront.
  - Net disbursal = advance − interest − fee.
  - Repayment = advance.
  - The effective annual cost is also reported.
- Every response carries `simulated: true` and a disclaimer. Nothing contacts a lender or a
  TReDS platform, and nothing moves money.

**What-if simulator.** The logic is in `simulator.py`. Supported adjustments:

- `delayed_customer_payment`, by invoice or by customer
- `partial_collection`
- `equipment_purchase`
- `additional_employee`, as monthly cost
- `unexpected_expense`
- `early_payment_discount`
- `invoice_financing`
- `reschedule_obligation`. Dates outside the obligation's recorded deferral terms are refused
  unless `allow_impermissible` is set, and salary, loan and tax obligations can never be
  rescheduled.

The simulator returns the baseline and simulated timelines, the difference per day, and the
lowest balance, shortfall and remaining funds for each. It reads data once, works on in-memory
copies and rolls back the session. Tests check that invoice balances, obligations, agreements,
allocations, financing rows and audit logs are unchanged.

## Frontend integration notes

- Dashboard sections: `cash.{bank,physical_cash,unsettled_gateway}` (each with `as_of`,
  `sources` and `notes`), `receivables`, `payables`, `overdue_invoices`,
  `partially_paid_invoices`, `upcoming_obligations`, `upcoming_customer_commitments`,
  `missed_instalments`, `unresolved_disputes`, `unmatched_bank_transactions`,
  `recent_verified_payments`, `collections_in_period`, `potential_cash_shortages` and
  `action_items`. Action items are sorted by priority and carry a `link` to the related record.
- Chart series are in `charts.cash_projection_expected` (weekly points),
  `charts.receivables_ageing` and `charts.collections_by_day`. Full daily timelines come from
  `/cash-flow`.
- Always show `confirmed_closing_paise` separately from `closing_paise`. Label projected
  collections as estimates and use the `disclaimer` text that comes with them.
- Show the financing disclaimer next to every financing screen. Never label an offer as approved.
- `docs/openapi.json` has been regenerated. Projection, dashboard and report bodies are plain
  JSON objects with the field names listed above.

## Notes for Phase 5 (reconciliation)

Agreed with the Phase 5 session:

- Phase 5's migration `c5e2a7b91f40` also revises `4c2d9e7a1b30`, so whichever branch merges
  second must add a merge revision.
- Unmatched bank lines are those with status `unmatched`, `recommended` or `partially_matched`.
  Once Phase 5's `classification` column exists, only `customer_receipt` lines count. This is
  detected automatically.
- Cash ledger conventions are `cash_payment` (+), `cash_deposit` (−) and
  `cash_payment_reversal` (−).

Phase 6 only reads `bank_transactions` (`booked_at`, `amount_paise`, `status`), `cash_ledger`
(`source_type`, `source_id`, `created_at`) and `reconciliation_decisions.payment_id`. Two
changes would improve accuracy without changing Phase 6's API:

- If Phase 5 adds a bank account identifier to statement imports, movements can be attributed
  per account.
- If Phase 5 marks Razorpay settlements as `settled`, unsettled gateway funds will drop
  automatically.
- Known gap: a cash deposit still in transit (Phase 5 `cash_deposits.status='recorded'`)
  has already left physical cash but is not yet on the bank statement. Until the two branches
  are merged and this is surfaced from `cash_deposits`, it is missing from both positions.
- Razorpay funds are excluded from the unsettled figure through `payments.settlement_status`.
  Phase 5 sets this when it links a settlement credit.

## Verified merge with Phase 5

A trial merge with Phase 5 (`claude/wizardly-heisenberg-73wc7v` @ 6a56609) was checked.
`ruff` is clean, `alembic check` finds no changes, and all 234 tests pass. The merge needs:

- **`app/api/v1/__init__.py`:** keep both import lists and both router loops.
- **`app/models/__init__.py`:** take the Phase 5 version, then add `CashBalanceSnapshot` to the
  import and to `__all__`.
- **`docs/openapi.json`:** regenerate with `python -m scripts.export_openapi`.
- **A no-op Alembic merge revision:** `down_revision = ('c5e2a7b91f40', 'b6f1c0de6a01')`.

After the merge, cash deposits Phase 5 records but has not yet matched (`status='recorded'`) are
reported as `deposits_in_transit`, both on the dashboard and at `/cash-position`. This closes the
gap noted above. They stay out of confirmed cash, because a bank balance recorded after the
deposit may already include them.
