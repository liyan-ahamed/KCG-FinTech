# CashBridge frontend API contract

Implemented routes: `/health`, `/health/ready`, `/health/db` and the **Phase 3 payment routes** listed in the next section. Every other path below is **planned** and returns 404 until its workflow is implemented; the frontend must not treat it as a successful mock.

## Phase 3 — implemented payment routes

Staff routes use `Authorization: Bearer <access_token>`; membership in `{org_id}` is checked in PostgreSQL (non-members get 404). Portal routes use the `X-Portal-Token` header (never a URL parameter) and see only the one invoice the token was issued for. No request accepts a payment amount: links are always for the verified outstanding balance. Details: [payments-razorpay.md](payments-razorpay.md).

| Method and path | Request | Response | Access |
|---|---|---|---|
| `POST /organizations/{org_id}/invoices/{id}/payment-link` | `{accept_partial?: bool}` | `{link:{id,invoice_id,provider_link_id,url,status,amount_paise,amount_paid_paise,accept_partial,expire_by,status_reason,created_at,currency},created}` — repeat calls return the same active link | Member |
| `GET /organizations/{org_id}/invoices/{id}/payment-links` | none | link list, newest first | Member |
| `GET /organizations/{org_id}/payment-links/{link_id}` | none | link | Member |
| `POST /organizations/{org_id}/payment-links/{link_id}/cancel` | none | link (`cancel_pending`; Razorpay cancellation via outbox); 409 if not active | Member |
| `POST /organizations/{org_id}/payment-links/{link_id}/sync?process_inline=bool` | none | `{webhook_event_id,duplicate,processing}` — pulls state from Razorpay API | Owner/admin/accountant |
| `GET /organizations/{org_id}/invoices/{id}/balance` | none | `{invoice_id,invoice_number,status,total_paise,approved_adjustments_paise,allocated_paise,outstanding_paise,payment_status,currency}`; `payment_status` ∈ draft, void, unpaid, partially_paid, paid | Member |
| `GET /organizations/{org_id}/invoices/{id}/payments` | none | transaction history: Payment list | Member |
| `GET /organizations/{org_id}/payments` | `requires_review?`, `status?`, `before?`, `limit?` | `{items:[Payment],next_cursor}` | Member |
| `GET /organizations/{org_id}/payments/{id}` | none | Payment: `{id,amount_paise,refunded_paise,unapplied_paise,status,method,method_detail,provider_payment_id,payment_link_id,captured_at,verification_source,settlement_status,counts_as_bank_cash,requires_review,review_reason,allocations:[…]}` | Member |
| `GET`/`POST /organizations/{org_id}/payments/{id}/receipt` | none | `{id,payment_id,receipt_number,snapshot,created_at}`; POST is idempotent | Member / owner/admin/accountant |
| `GET /organizations/{org_id}/webhook-events` | `status?` | events routed to the org | Owner/admin |
| `POST /organizations/{org_id}/webhook-events/{id}/replay` | none | event; only failed or needs-review events | Owner/admin |
| `POST /organizations/{org_id}/customers/{id}/portal-tokens` | `{invoice_id,expires_at}` | `{id,token,invoice_id,expires_at}` — token shown once, max 30 days | Member |
| `GET /portal/invoices/{id}/balance` | none | balance | Portal token |
| `GET /portal/invoices/{id}/payment-options` | none | `{outstanding_paise,payable,reason,full_payment_paise,partial_payments_allowed,minimum_partial_paise,active_link,note}` | Portal token |
| `POST /portal/invoices/{id}/payment-link` | `{accept_partial?}` | `{url,status,amount_paise,amount_paid_paise,accept_partial,expire_by}` | Portal token |
| `GET /portal/invoices/{id}/payments` | none | verified payments only: `{id,amount_paise,allocated_to_invoice_paise,refunded_paise,status,method,method_detail,transaction_reference,captured_at,receipt_id}` | Portal token |
| `GET /portal/invoices/{id}/payment-status` | none | `{payment_status,outstanding_paise,last_verified_payment_at,note}`; poll after the Razorpay redirect, whose query parameters are ignored | Portal token |
| `GET /portal/invoices/{id}/receipts`, `GET /portal/invoices/{id}/receipts/{receipt_id}` | none | receipts for the invoice | Portal token |
| `POST /webhooks/razorpay` | raw signed body, `X-Razorpay-Signature`, `X-Razorpay-Event-Id` | 204 (also for duplicates); 401 bad signature; 400 bad JSON; 503 secret not configured | Public, verified signature |

Errors: 409 invoice not issued, already paid or below 100 paise; 502 Razorpay rejected/unavailable; 503 Razorpay not configured.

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
| Documents | `POST /organizations/{org_id}/invoices/{id}/documents` | multipart file and metadata | Document metadata | Member |
| Payments | `GET/POST /organizations/{org_id}/payments` | filters / `{customer_id,amount_paise,method,external_reference}` | list / Payment | Member / staff+ |
| Payments | `POST /organizations/{org_id}/payments/{id}/approve` | `{}` | confirmed Payment | Accountant; cash requires explicit approval |
| Payments | `POST /organizations/{org_id}/payments/{id}/allocations` | `{invoice_id,amount_paise,currency:"INR"}` | Allocation | Accountant |
| Payments | Payment links, webhooks, receipts | see Phase 3 section | implemented | — |
| Portal | `POST /organizations/{org_id}/customers/{id}/portal-tokens` | `{expires_at}` | one-time portal URL | Staff+ |
| Portal | `GET /portal/invoices` | none | visible invoice list | Portal token |
| Portal | `GET /portal/invoices/{id}` | none | invoice and balance | Portal token |
| Portal | `POST /portal/invoices/{id}/disputes` | `{reason}` | Dispute | Portal token |
| Portal | `POST /portal/invoices/{id}/agreements` | `{proposed_due_date,instalments?}` | proposed Agreement | Portal token |
| Disputes | `GET /organizations/{org_id}/disputes` | filters | list | Member |
| Disputes | `GET /organizations/{org_id}/disputes/{id}` | none | Dispute, messages, requests | Member |
| Disputes | `POST /organizations/{org_id}/disputes/{id}/messages` | `{body}` | Message | Staff+ or scoped portal |
| Disputes | `POST /organizations/{org_id}/disputes/{id}/document-requests` | `{description}` | Document request | Staff+ |
| Disputes | `POST /organizations/{org_id}/disputes/{id}/resolve` | `{resolution,reason}` | Dispute | Admin |
| Negotiation | `GET /organizations/{org_id}/agreements` | filters | list | Member |
| Negotiation | `POST /organizations/{org_id}/agreements/{id}/accept` | `{}` | Agreement | Admin |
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
