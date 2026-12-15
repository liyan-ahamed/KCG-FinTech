# Phase 4: Payment Resolution Centre and Smart Payment Negotiation

Base URL `/api/v1`. Money is integer INR paise. Errors: `{ "detail": "reason" }` with 400 (business validation), 401 (missing or invalid token), 403 (role not allowed), 404 (not found or not visible to the caller), 409 (state conflict or stale balance), 413 (upload too large), 503 (payment provider unavailable or unconfigured). Lists: `{ "items": [...], "next_cursor": "..." | null }`, newest first, `?cursor=&limit=` (max 200).

## Authentication and authorization

- **Staff**: `Authorization: Bearer <JWT access token>`. Every route checks active membership of `{org_id}` **in the database**; JWT role claims are ignored. Non-members get 404.
  - Member (any role): view, message, upload, request documents or information, start review, propose or counter, create payment links, issue portal tokens.
  - Owner/admin/accountant: assign and prioritise disputes, cancel payment links.
  - **Owner/admin only**: resolve or reject disputes; approve or reject agreements; cancel active agreements. Business proposals made by owner/admin carry business approval; others wait for it.
- **Customer portal**: the `X-Portal-Token` header, with a token issued by staff through the Phase 2 routes: `POST /organizations/{org_id}/customers/{customer_id}/portal-tokens` (customer-scoped) or `POST /organizations/{org_id}/invoices/{invoice_id}/portal-tokens` (invoice-scoped), body `{expires_at?}`; the response has `token` and the shareable `url`. Only a keyed hash is stored. A token sees only its customer's issued/void receivable invoices; an invoice-scoped token is limited to that invoice. Everything else returns 404. `GET /portal/invoices` and `GET /portal/invoices/{id}` are the Phase 2 routes and include `active_agreement_id`.

## Payment Resolution Centre

Categories (`category`): `general`, `incorrect_amount` (requires `disputed_amount_paise`), `incomplete_delivery`, `quality_issue`, `missing_documents`, `approval_delay`, `expected_payment_date` (requires `expected_payment_date`). Priority: `low|medium|high|urgent`, defaulted by category and changeable by staff. A customer can have only one active request per invoice and category.

Status transitions:

```
open → reviewing | awaiting_customer | resolved | rejected
reviewing → awaiting_customer | resolved | rejected
awaiting_customer → reviewing | resolved | rejected   (a customer reply or upload returns it to reviewing)
resolved, rejected: final
```

Disputes never change invoice balances. Credits agreed during resolution go through the financial adjustment approval workflow.

| Method and path | Body | Notes |
|---|---|---|
| `POST /portal/invoices/{id}/disputes` | `{reason, category?, disputed_amount_paise?, expected_payment_date?}` | v1 `{reason}` still works |
| `GET /portal/disputes`, `GET /portal/disputes/{id}` | | detail: `{dispute, messages, document_requests, documents}` |
| `POST /portal/disputes/{id}/messages` | `{body}` | |
| `POST /portal/disputes/{id}/document-requests` | `{description, due_date?}` | customer asks the business for a PO or delivery document (`direction: to_business`) |
| `POST /portal/disputes/{id}/documents` | multipart `file`, `note?`, `document_request_id?`, `document_type?` | PNG, JPG/JPEG, WebP or PDF, up to 5 MB ([documents.md](documents.md)) |
| `GET /portal/invoices/{id}/resolution-history` | | invoice, disputes with messages, agreements, instalments |
| `GET /organizations/{org_id}/disputes` | `status[]`, `category[]`, `priority[]`, `assigned_to`, `unassigned`, `invoice_id`, `customer_id` | |
| `GET /organizations/{org_id}/disputes/{id}` and `/history` | | detail; audit trail |
| `POST /organizations/{org_id}/disputes/{id}/assignment` | `{assigned_to?, priority?}` | open → reviewing |
| `POST .../{id}/review` | | open → reviewing |
| `POST .../{id}/messages` | `{body}` | |
| `POST .../{id}/request-information` | `{body}` | → awaiting_customer |
| `POST .../{id}/document-requests` | `{description, due_date?}` | `direction: to_customer`, → awaiting_customer |
| `POST .../{id}/document-requests/{rid}/review` | `{decision: accepted\|rejected, note?}` | a rejected request can be resubmitted |
| `POST .../{id}/documents` | multipart `file`, `note?`, `document_request_id?`, `document_type?` | staff supporting documents; fulfils `to_business` requests |
| `POST .../{id}/resolve` | `{resolution: resolved\|rejected, reason}` | owner/admin |

Every action writes an audit log entry and a dispute message (system messages record assignments, status changes and document events), and notifies the other party.

## Smart payment negotiation

Each proposal is one agreement row. Counteroffers set the old row to `countered` and create a new row with `previous_agreement_id`. Kinds:

| kind | Terms | Who may propose | Schedule created on activation |
|---|---|---|---|
| `extension` | `proposed_due_date` (after the invoice due date, within 366 days) | customer, business | 1 instalment for the full balance |
| `instalment` | `instalments:[{due_date,amount_paise}]` or `instalment_count` + `first_due_date` + `frequency` (`weekly\|fortnightly\|monthly`) | customer, business | 2–36 instalments; they must sum exactly to the balance |
| `commitment` | `proposed_due_date`, `amount_paise?` (defaults to the balance) | customer, business | 1 instalment for the committed amount |
| `early_discount` | `discount_paise`, `discount_deadline` (no later than the due date); `expires_at` no later than the deadline | business only | 1 instalment for the balance minus the discount, due on the deadline |

Every proposal stores `payable_paise` (the outstanding balance), `expires_at` (default 7 days) and `customer_decision` / `business_decision` (`pending|accepted|rejected`). The proposer's own side is accepted automatically (business only when proposed by an owner/admin). The agreement becomes active only when both sides have accepted. At activation the invoice balance must still match `payable_paise`; otherwise the result is a 409, and the parties should counter.

```
proposed → accepted | rejected | countered | expired | cancelled
accepted → completed | replaced | cancelled
```

- **One open proposal and one active agreement per invoice**, enforced by PostgreSQL partial unique indexes. To change an active agreement, propose with `replaces_agreement_id`. When the replacement activates, the old agreement becomes `replaced` and its unpaid instalments `cancelled`.
- **Cancellation**: the proposer or an owner/admin may withdraw a proposal. Only an owner/admin may cancel an active agreement; customers propose a replacement instead.
- **No customer-side financial changes**: invoice `total_paise` and `due_date` are never modified. The active schedule governs collection.

| Staff | Portal |
|---|---|
| `GET /organizations/{org_id}/agreements` (`status[]`, `kind[]`, `invoice_id`) | `GET /portal/agreements` |
| `GET /organizations/{org_id}/agreements/{id}`: `{agreement, instalments, history, events}` | `GET /portal/agreements/{id}` |
| `POST /organizations/{org_id}/invoices/{invoice_id}/agreements` | `POST /portal/invoices/{id}/agreements` |
| `POST /organizations/{org_id}/agreements/{id}/counter` | `POST /portal/agreements/{id}/counter` |
| `POST /organizations/{org_id}/agreements/{id}/approve` (alias `/accept`) | `POST /portal/agreements/{id}/accept` |
| `POST /organizations/{org_id}/agreements/{id}/reject` `{reason}` | `POST /portal/agreements/{id}/reject` `{reason}` |
| `POST /organizations/{org_id}/agreements/{id}/cancel` `{reason}` | `POST /portal/agreements/{id}/cancel` `{reason}` (own proposals) |

## Instalments and payments

- Rounding: equal integer parts; the **final instalment absorbs the remainder** (100 001 paise in 3 parts gives 33 333 / 33 333 / 33 335).
- Instalment status is derived, not edited: active allocations made to the invoice after activation are applied in sequence order. The result is `pending`, `partially_paid`, `paid`, or `missed` (past due and unpaid); `cancelled` applies to replaced or cancelled agreements. Fulfilment is recomputed whenever the allocation service allocates a verified payment or an adjustment is approved, and by the reminder task. When the invoice balance reaches 0 the agreement becomes `completed`.
- `GET /organizations/{org_id}/instalments` filters: `status[]`, `due_from`, `due_to`, `invoice_id`, `agreement_id`. Use it for the upcoming and missed views.
- **Early payment discount**: when the required payment has been allocated on or before `discount_deadline`, an **approved financial adjustment** of minus the remaining balance (at most `discount_paise`) is created. It links to the agreement through `agreement_id` (unique), and the approver is the owner/admin who approved the agreement. The original invoice amount is not changed. If the deadline passes unmet, the reminder task cancels the agreement and the normal invoice terms apply again.

## Payment links (Razorpay)

Phase 4 adds `POST /organizations/{org_id}/instalments/{id}/payment-link` and `POST /portal/instalments/{id}/payment-link` (body `{accept_partial?}`). They use the Phase 3 payment link service, so links are paid, verified, allocated and receipted through the Phase 3 webhook and outbox pipeline. Invoice links, listing, cancellation and sync are the Phase 3 routes ([api-contract-v1.md](api-contract-v1.md), [payments-razorpay.md](payments-razorpay.md)).

- At most one collectable link (`created` or `partially_paid`) per invoice, enforced by a partial unique index. A matching request returns the existing link; a different one retires the old link (`cancel_pending`, cancelled at Razorpay through the outbox) and creates a new one.
- While an agreement is active, full-invoice links return 409 and portal payment options report `payable: false`; collect through instalment links. Activating, replacing or cancelling an agreement retires the affected links.
- An instalment link asks for the smaller of the instalment's remaining amount and the invoice balance. When either changes (another payment, refund, adjustment), the stale link is retired.
- With no Razorpay Test Mode keys configured the routes return 503.

## Reminders and notifications (Celery)

The `beat` service runs `cashbridge.reminders.run` hourly and `cashbridge.notifications.deliver_email` every 5 minutes. Both are idempotent: every reminder has a dedupe key that is unique per organization.

| Category | Trigger | Recipients |
|---|---|---|
| `invoice_upcoming` | due within `REMINDER_UPCOMING_DAYS` (3) | customer |
| `invoice_overdue` | overdue stages `REMINDER_OVERDUE_STAGES` (1, 7, 14, 30 days) | customer and organization |
| `instalment_upcoming` / `instalment_missed` | instalment due soon / past due unpaid | customer / customer and organization |
| `commitment_missed` | committed payment not received | customer and organization |
| `offer_expiring` | proposal expires within 48 h; expired proposals become `expired` | the party yet to respond |
| `dispute_update`, `negotiation_update` | workflow events | the other party |

Invoice reminders are skipped for invoices governed by an active extension or instalment agreement. Overdue reminders pause while a dispute is active (except an `expected_payment_date` notice).

In-app: `GET /organizations/{org_id}/notifications?unread=`, `POST .../notifications/{id}/read`; `GET /portal/notifications`, `POST /portal/notifications/{id}/read`. Organization-wide notifications are shared by all members, so marking one read marks it for everyone.

Preferences: `GET`/`PUT /organizations/{org_id}/notification-preferences` and `/portal/notification-preferences`, body `{preferences:[{category,in_app,email}]}`. Defaults are in-app on and email off. When both are off, nothing is created.

Email is optional and needs no paid service: set `EMAIL_ENABLED=true` and the `SMTP_*` and `EMAIL_FROM` settings for any SMTP server. While it is disabled, pending emails are marked `skipped`.

## Database changes (revision `4c2d9e7a1b30`)

The migration is additive: new columns are nullable or have defaults, and legacy rows are backfilled (instalment `invoice_id` and `sequence`; accepted agreements marked as accepted by both sides). No amount or balance column is rewritten.

- `disputes`: category, priority, raised_by_type, disputed_amount_paise, expected_payment_date, assignment, resolution and activity fields; status adds `awaiting_customer`.
- `dispute_messages`: author_user_id, document_id. `document_requests`: direction, requested_by, due_date, fulfilled, review fields.
- `payment_agreements`: kind, proposer, previous_agreement_id, replaces_agreement_id, payable, amount, discount, deadline, expires_at, proposed_schedule, eligibility, two-sided decisions and lifecycle timestamps; new statuses; partial unique indexes for open and active agreements.
- `instalment_schedules`: invoice_id, sequence, paid_paise, status, paid_at, missed_at.
- `financial_adjustments.agreement_id`; `financial_documents.source` and `size_bytes`; `razorpay_payment_links.purpose` and `instalment_id`. (Portal token scope and the link amount, expiry, cancellation and active-link index come from revisions `574a895d6b9b` and `8d8c73136099`.)
- New tables: `notifications`, `notification_preferences`.

Document bytes are kept in durable shared storage (PostgreSQL `document_blobs` by default); see [documents.md](documents.md) for viewing and downloading.
