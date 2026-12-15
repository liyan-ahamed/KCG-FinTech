# CashBridge frontend API contract, v1

**Phase 2 status:** authentication, organizations and memberships, customers, suppliers, invoices, the customer portal and audit-log reads are implemented; see [Implemented in Phase 2](#implemented-in-phase-2) and the generated [OpenAPI specification](openapi.json) (also served live at `/docs` and `/openapi.json`). Phase 3 payment routes are listed below, and Phase 4 (Payment Resolution Centre, negotiation, instalments, instalment payment links, notifications) is in [phase4-payment-resolution.md](phase4-payment-resolution.md); routes marked **(Phase 4: implemented)** in the table below are live. Every other route in the table is still **planned** and returns 404 until its workflow ships; the frontend must not treat it as a successful mock.

## Phase 3 — implemented payment routes

Staff routes use `Authorization: Bearer <access_token>`; membership in `{org_id}` is checked in PostgreSQL (non-members get 404). Portal routes use the `X-Portal-Token` header (never a URL parameter): an invoice-scoped token sees only its invoice, a customer-scoped token sees that customer's issued receivable invoices. No request accepts a payment amount: links are always for the verified outstanding balance, or for an open instalment of an active agreement (Phase 4). While an agreement is active, the full-invoice link routes return 409 and payment options report `payable: false`. Details: [payments-razorpay.md](payments-razorpay.md).

| Method and path | Request | Response | Access |
|---|---|---|---|
| `POST /organizations/{org_id}/invoices/{id}/payment-link` | `{accept_partial?: bool}` | `{link:{id,invoice_id,purpose,instalment_id,provider_link_id,url,status,amount_paise,amount_paid_paise,accept_partial,expire_by,status_reason,created_at,currency},created}` — repeat calls return the same active link | Write (not auditor) |
| `GET /organizations/{org_id}/invoices/{id}/payment-links` | none | link list, newest first | Member |
| `GET /organizations/{org_id}/payment-links/{link_id}` | none | link | Member |
| `POST /organizations/{org_id}/payment-links/{link_id}/cancel` | none | link (`cancel_pending`; Razorpay cancellation via outbox); 409 if not active | Write (not auditor) |
| `POST /organizations/{org_id}/payment-links/{link_id}/sync?process_inline=bool` | none | `{webhook_event_id,duplicate,processing}` — pulls state from Razorpay API | Owner/admin/accountant |
| `GET /organizations/{org_id}/invoices/{id}/balance` | none | `{invoice_id,invoice_number,status,total_paise,approved_adjustments_paise,allocated_paise,outstanding_paise,payment_status,currency}`; `payment_status` ∈ draft, void, unpaid, partially_paid, paid | Member |
| `GET /organizations/{org_id}/invoices/{id}/payments` | none | transaction history: Payment list | Member |
| `GET /organizations/{org_id}/payments` | `requires_review?`, `status?`, `before?`, `limit?` | `{items:[Payment],next_cursor}` | Member |
| `GET /organizations/{org_id}/payments/{id}` | none | Payment: `{id,amount_paise,refunded_paise,unapplied_paise,status,method,method_detail,provider_payment_id,payment_link_id,captured_at,verification_source,settlement_status,counts_as_bank_cash,requires_review,review_reason,allocations:[…]}` | Member |
| `GET`/`POST /organizations/{org_id}/payments/{id}/receipt` | none | `{id,payment_id,receipt_number,snapshot,created_at}`; POST is idempotent | Member / owner/admin/accountant |
| `GET /organizations/{org_id}/webhook-events` | `status?` | events routed to the org | Owner/admin |
| `POST /organizations/{org_id}/webhook-events/{id}/replay` | none | event; only failed or needs-review events | Owner/admin |
| `GET /portal/invoices/{id}/balance` | none | balance | Portal token |
| `GET /portal/invoices/{id}/payment-options` | none | `{outstanding_paise,payable,reason,full_payment_paise,partial_payments_allowed,minimum_partial_paise,active_link,note}` | Portal token |
| `POST /portal/invoices/{id}/payment-link` | `{accept_partial?}` | `{url,status,amount_paise,amount_paid_paise,accept_partial,expire_by}` | Portal token |
| `GET /portal/invoices/{id}/payments` | none | verified payments only: `{id,amount_paise,allocated_to_invoice_paise,refunded_paise,status,method,method_detail,transaction_reference,captured_at,receipt_id}` | Portal token |
| `GET /portal/invoices/{id}/payment-status` | none | `{payment_status,outstanding_paise,last_verified_payment_at,note}`; poll after the Razorpay redirect, whose query parameters are ignored | Portal token |
| `GET /portal/invoices/{id}/receipts`, `GET /portal/invoices/{id}/receipts/{receipt_id}` | none | receipts for the invoice | Portal token |
| `POST /webhooks/razorpay` | raw signed body, `X-Razorpay-Signature`, `X-Razorpay-Event-Id` | 204 (also for duplicates); 401 bad signature; 400 bad JSON; 503 secret not configured | Public, verified signature |

Portal links come from the Phase 2 portal-token routes (`POST /organizations/{org_id}/invoices/{id}/portal-tokens` or `/customers/{id}/portal-tokens`). Payment links are only created for issued receivable invoices.

Errors: 409 invoice not issued, not receivable, already paid or below 100 paise; 502 Razorpay rejected/unavailable; 503 Razorpay not configured.

## Full planned contract

Base URL: `/api/v1`. JSON uses `snake_case`. Monetary values are **integer INR paise**, with `currency: "INR"` where supplied. IDs are UUID strings; times are ISO 8601 UTC and dates are `YYYY-MM-DD`. Errors use `{ "detail": "reason" }`; validation errors use FastAPI's 422 `detail` list. Paginated lists use `{ "items": [...], "next_cursor": null }`. `Authorization: Bearer <access_token>` is required unless marked public or portal. The token's user must have an active membership in the `organization_id` in the path. A route must enforce that membership in the database; JWT roles alone are insufficient. Owner/admin manage staff and approvals; accountant confirms financial records; staff can draft and view. All writes require audit entries.

| Area | Method and path | Request JSON or parameters | Response JSON shape | Access |
|---|---|---|---|---|
| Auth | `POST /auth/register` | `{email,full_name,password}` | `UserResponse` | Public |
| Auth | `POST /auth/login` | `{email,password}` | `{access_token,refresh_token,token_type}` | Public |
| Auth | `POST /auth/refresh` | `{refresh_token}` | Token pair | Public, valid refresh token |
| Auth | `POST /auth/logout` | `{refresh_token}` | 204 | Bearer |
| Auth | `GET /auth/me` | none | `{id,email,full_name,is_active}` | Bearer |
| Organizations | `POST /organizations` | `{name,slug}` | Organization | Bearer |
| Organizations | `GET /organizations` | none | Organization list | Bearer |
| Organizations | `GET /organizations/{org_id}` | none | Organization | Member |
| Organizations | `POST /organizations/{org_id}/memberships` | `{user_id,role}` | Membership | Owner/admin |
| Customers | `GET/POST /organizations/{org_id}/customers` | list filters / `{name,email,phone,external_ref}` | list / Customer | Member / staff+ |
| Customers | `GET/PATCH /organizations/{org_id}/customers/{id}` | none / `{name?,email?,phone?}` | Customer | Member / staff+ |
| Suppliers | `GET/POST /organizations/{org_id}/suppliers` | list filters / `{name,email,external_ref}` | list / Supplier | Member / staff+ |
| Suppliers | `GET/PATCH /organizations/{org_id}/suppliers/{id}` | none / partial supplier | Supplier | Member / staff+ |
| Invoices | `GET/POST /organizations/{org_id}/invoices` | filters / `{customer_id,number,due_date,items:[{description,quantity,unit_price_paise}]}` | list / Invoice | Member / staff+ |
| Invoices | `GET /organizations/{org_id}/invoices/{id}` | none | Invoice with items and computed `outstanding_paise` | Member |
| Invoices | `POST /organizations/{org_id}/invoices/{id}/issue` | `{}` | Invoice | Admin/staff |
| Invoices | `POST /organizations/{org_id}/invoices/{id}/void` | `{reason}` | Invoice | Owner/admin |
| Invoices | `POST /organizations/{org_id}/invoices/{id}/adjustments` | `{amount_paise,reason}` | proposed adjustment | Accountant |
| Invoices | `POST /organizations/{org_id}/adjustments/{id}/approve` | `{}` | approved adjustment | Owner/admin |
| Documents | `POST /organizations/{org_id}/invoices/{id}/documents` **(implemented)** | multipart `file`, `document_type?`, `payment_id?` | Document metadata; bytes in durable shared storage. Also `POST`/`GET /organizations/{org_id}/documents`, `/{id}`, `/{id}/content`, `/{id}/download` and `/portal/documents/...`: see [documents.md](documents.md) | Write to upload, Read to view |
| Payments | `GET/POST /organizations/{org_id}/payments` | filters / `{customer_id,amount_paise,method,external_reference}` | list / Payment | Member / staff+ |
| Payments | `POST /organizations/{org_id}/payments/{id}/approve` | `{}` | confirmed Payment | Accountant; cash requires explicit approval |
| Payments | `POST /organizations/{org_id}/payments/{id}/allocations` | `{invoice_id,amount_paise,currency:"INR"}` | Allocation | Accountant |
| Payments | Payment links, webhooks, receipts | see Phase 3 section | implemented | — |
| Payments | `POST /organizations/{org_id}/instalments/{id}/payment-link` **(Phase 4: implemented)** | `{accept_partial?}` | `{link,created}` as the Phase 3 invoice link, `purpose:"instalment"`; amount = min(instalment remaining, outstanding) | Write (not auditor) |
| Portal | `POST /organizations/{org_id}/customers/{id}/portal-tokens` (Phase 2: implemented) | `{expires_at?}` | `{id,token,url,expires_at,...}`; token shown once | Write |
| Portal | `GET /portal/invoices`, `GET /portal/invoices/{id}` (Phase 2: implemented) | none | visible invoices with balance and `active_agreement_id` | Portal token |
| Portal | `POST /portal/instalments/{id}/payment-link` **(Phase 4: implemented)** | `{accept_partial?}` | portal link | Portal token |

| Reconciliation | `POST /organizations/{org_id}/bank-imports` | multipart CSV | Import with row counts | Accountant |
| Reconciliation | `GET /organizations/{org_id}/bank-transactions` | filters | list | Accountant |
| Reconciliation | `POST /organizations/{org_id}/bank-transactions/{id}/recommend` | `{}` | candidates, scores, factors, model_version | Accountant |
| Reconciliation | `POST /organizations/{org_id}/bank-transactions/{id}/decisions` | `{action,allocations:[{invoice_id,amount_paise}],reason?}` | Decision and allocations | Accountant |
| Dashboard | `GET /organizations/{org_id}/dashboard` | none | `{receivables_paise,overdue_paise,disputed_count,upcoming_obligations_paise}` | Member |
| Working capital | `GET /organizations/{org_id}/working-capital` | `as_of` optional | `{cash_paise,receivables_paise,obligations_paise,net_paise,as_of}` | Member |
| Financing | `POST /organizations/{org_id}/financing/simulations` | `{invoice_id,requested_paise}` | `{request_id,advance_paise,fee_paise,repayment_paise,simulated:true}` | Admin |

Example invoice creation request:

```json
{"customer_id":"4e40576e-7364-4d91-8e87-a4f74c02faae","number":"INV-2026-001","due_date":"2026-12-30","items":[{"description":"Packaging supply","quantity":2,"unit_price_paise":125000}]}
```

Example invoice response (amounts computed by backend):

```json
{"id":"009098b7-377c-40ae-aaf6-a0e4473a5838","organization_id":"92edbbcb-314d-4d84-9ba1-e883452721be","customer_id":"4e40576e-7364-4d91-8e87-a4f74c02faae","number":"INV-2026-001","status":"issued","due_date":"2026-12-30","total_paise":250000,"outstanding_paise":175000,"currency":"INR","created_at":"2026-12-15T10:00:00Z"}
```

Example reconciliation recommendation, including multiple invoice and no match support:

```json
{"candidates":[{"invoice_ids":["009098b7-377c-40ae-aaf6-a0e4473a5838"],"score":0.92,"factors":{"reference":"invoice number"}},{"invoice_ids":["009098b7-377c-40ae-aaf6-a0e4473a5838","376760cf-193c-4489-9d2f-774f32867f66"],"score":0.65,"factors":{"amount":"combined balance"}}],"model_version":"rules-1","requires_manual_review":true}
```

No match uses `candidates: []`. A recommendation does not alter money or status. Accountant confirmation invokes the backend allocation service and can fail with 409 for stale balances.

## Implemented in Phase 2

All paths are under `/api/v1`. "Member" means any active membership of `{org_id}`; membership is re-checked in the database on every request and non-members receive 404.

Roles (stored value = business role): `owner` = business owner, `admin` = finance manager, `accountant`, `staff` = employee, `auditor` = read-only reviewer (new in Phase 2).

| Access group | Roles |
|---|---|
| Read | owner, admin, accountant, staff, auditor |
| Write | owner, admin, accountant, staff |
| Finance | owner, admin, accountant |
| Manage | owner, admin (only an owner may grant, change or remove owner access; the last owner cannot be removed or demoted) |
| Audit read | owner, admin, auditor |

| Method and path | Access | Notes |
|---|---|---|
| `POST /auth/register` | Public | `201 UserResponse`; 409 on duplicate email; email is lowercased; password 12–128 chars |
| `POST /auth/login` | Public | `{access_token,refresh_token,token_type,expires_in}`; 401 `Invalid credentials` for any failure |
| `POST /auth/refresh` | Public | Rotates the refresh token. Reusing a rotated token revokes the whole token family (401) |
| `POST /auth/logout` | Bearer | `{refresh_token}` → 204; revokes that token family |
| `GET /auth/me` | Bearer | |
| `POST /organizations`, `GET /organizations` | Bearer | Creator becomes owner. List returns `{items,next_cursor}` with the caller's `role` per organization |
| `GET /organizations/{org_id}` / `PATCH` | Read / Manage | `PATCH {name?,slug?}` |
| `GET /organizations/{org_id}/memberships` | Read | `include_inactive` filter |
| `POST /organizations/{org_id}/memberships` | Manage | `{user_id \| email, role}`; the user must already be registered |
| `PATCH /organizations/{org_id}/memberships/{id}` | Manage | `{role}` |
| `DELETE /organizations/{org_id}/memberships/{id}` | Manage | Deactivates (204); history is kept |
| `GET /organizations/{org_id}/audit-logs` | Audit read | Filters `entity_type`, `entity_id`, `action` |
| `GET/POST /organizations/{org_id}/customers` | Read / Write | Filters `q`, `archived`, `include_archived`; body `{name,email?,phone?,external_ref?,address?,gstin?}` |
| `GET/PATCH /organizations/{org_id}/customers/{id}` | Read / Write | Response adds `balance{invoice_count,open_invoice_count,total_invoiced_paise,outstanding_paise,overdue_paise}` |
| `POST /organizations/{org_id}/customers/{id}/archive` / `restore` | Finance | Archived records keep invoices and history but cannot receive new invoices |
| `GET /organizations/{org_id}/customers/{id}/invoices` | Read | |
| Same five routes under `/suppliers` | Same | Supplier balances cover payable invoices |
| `GET/POST /organizations/{org_id}/invoices` | Read / Write | Filters `kind`, `status`, `payment_status`, `customer_id`, `supplier_id`, `q`, `due_from`, `due_to`, `overdue` |
| `GET/PATCH /organizations/{org_id}/invoices/{id}` | Read / Write | Detail includes `items` and `payments`. `PATCH` is draft-only; `items` replaces all lines |
| `POST /organizations/{org_id}/invoices/{id}/items` | Write | Draft only |
| `PATCH/DELETE /organizations/{org_id}/invoices/{id}/items/{item_id}` | Write | Draft only; returns the recalculated invoice |
| `POST /organizations/{org_id}/invoices/{id}/issue` | Write | Requires ≥1 item and total > 0; sets `issue_date` (if empty) and `issued_at` |
| `POST /organizations/{org_id}/invoices/{id}/void` | Manage | `{reason}`; cancellation. 409 while active payment allocations exist |
| `POST /organizations/{org_id}/invoices/{id}/portal-tokens` | Write | Invoice-scoped portal link; issued receivable invoices only |
| `POST /organizations/{org_id}/customers/{id}/portal-tokens` | Write | Customer-scoped portal link (all of the customer's issued invoices) |
| `GET /organizations/{org_id}/portal-tokens` | Read | Filters `customer_id`, `invoice_id`, `active`; never returns token values |
| `POST /organizations/{org_id}/portal-tokens/{id}/revoke` | Write | Idempotent |
| `GET /portal/invoices`, `GET /portal/invoices/{id}` | Portal token | `X-Portal-Token` header. Payment history, balance and receipts are the Phase 3 portal routes |

### Invoice amounts and statuses

- Line: `gross = quantity × unit_price_paise`; `taxable = gross − discount_paise`; `tax_paise = round_half_up(taxable × tax_rate_bps / 10000)`; `line_total_paise = taxable + tax_paise`. Invoice `subtotal_paise`, `discount_paise`, `tax_paise` and `total_paise` are sums of the lines. Rounding happens per line, to the paise, half up.
- `paid_paise` (active allocations), `adjustments_paise` (approved adjustments) and `outstanding_paise = total + adjustments − paid` are always derived and are not accepted in requests. Unknown fields in `PATCH` bodies are rejected with 422.
- Three independent statuses: `status` (lifecycle `draft|issued|void`), `payment_status` (`unpaid|partially_paid|paid`, derived) and `dispute_status` (`none` or the latest dispute's status, derived). `is_overdue` is derived as well.

### Customer portal

Creating a portal token returns `{id, token, url, expires_at, ...}` once; only an HMAC of the token is stored. `expires_at` defaults to 14 days, must be at least 5 minutes and at most `PORTAL_TOKEN_MAX_DAYS` (default 30) days ahead. The shareable `url` is `{FRONTEND_URL}/portal#token=<token>`; the token is in the URL fragment so browsers never send it to servers or proxies. The portal page should read it from `location.hash` and send it as the `X-Portal-Token` header. Expired, revoked or unknown tokens return 401; invoices outside the token's scope, drafts, payables and other customers' invoices return 404. Portal responses exclude internal fields (organization and customer IDs, notes, creators).

### Changes from the Phase 1 plan

- Portal tokens may be invoice-scoped (new route `POST /invoices/{id}/portal-tokens`) in addition to the planned customer-scoped route; `expires_at` is optional.
- Invoices gain `kind` (`receivable` default, or `payable` with `supplier_id`), `issue_date`, `notes`, amount breakdown fields and per-item `discount_paise` and `tax_rate_bps`. The planned create body still works unchanged.
- Invoice responses add `payment_status`, `dispute_status`, `is_overdue`, `paid_paise`, `adjustments_paise`, `voided_at` and `void_reason`. `outstanding_paise` is also present on list items.
- Token responses add `expires_in`. `POST /organizations/{org_id}/memberships` also accepts `email` instead of `user_id`.
- New `auditor` role. Member lists, organization lists and portal invoice lists use the `{items,next_cursor}` envelope; organization and membership lists always return `next_cursor: null`.
- Additional routes: organization `PATCH`, membership `PATCH`/`DELETE`, party archive/restore/invoices, invoice item routes, invoice payments, portal-token list/revoke, portal invoice payments and audit-log reads.

Cursor pagination: pass `limit` (1–200, default 50) and the previous response's `next_cursor` as `cursor`. Write conflicts (duplicate numbers or slugs, illegal transitions, financial safeguards) return 409 `{detail}`.

## Phase 4 contract changes

All changes are additive; every Phase 1 request body above remains valid.

- `DisputeResponse.status` adds `awaiting_customer`; responses add `category`, `priority`, `raised_by_type`, `disputed_amount_paise`, `expected_payment_date`, `resolution_reason`, `resolved_at`, `last_activity_at` (staff responses also `assigned_to`, `assigned_at`, `resolved_by`).
- `AgreementResponse.status` adds `countered`, `expired`, `replaced`, `completed`; responses add `kind`, decision fields, terms and timestamps.
- `InstalmentResponse` adds `invoice_id`, `sequence`, `paid_paise`, `remaining_paise`, `status`, `paid_at`, `missed_at`.
- `DocumentRequestResponse` adds `direction`, `due_date`, `fulfilled_at`, `reviewed_at`, `review_note`.
- Portal routes authenticate with the `X-Portal-Token` header (not a JWT), like the Phase 2 and Phase 3 portal routes. Document uploads are `multipart/form-data`.
- Invoice payment links and portal tokens are the Phase 3 and Phase 2 routes; Phase 4 adds instalment payment links.
- New endpoints are listed in [phase4-payment-resolution.md](phase4-payment-resolution.md).
