# CashBridge frontend API contract, Phase 1

Paths below are **planned** unless marked **(Phase 4: implemented)**. Implemented routes: `/health`, `/health/ready`, `/health/db` and the Phase 4 Payment Resolution Centre, negotiation, instalment, payment link, portal and notification routes listed in [phase4-payment-resolution.md](phase4-payment-resolution.md). A planned route returns 404 until its workflow is implemented; the frontend must not treat it as a successful mock.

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
| Payments | `POST /organizations/{org_id}/invoices/{id}/payment-link` **(Phase 4: implemented)** | `{}` | `{id,url,status}` plus `purpose,amount_paise,instalment_id,expires_at`; 409 while an agreement governs the invoice or another link is active; 503 when Razorpay keys are unset | Staff+ |
| Payments | `POST /webhooks/razorpay` | raw signed Razorpay payload | 204; duplicates safely acknowledged | Public, verified signature |
| Portal | `POST /organizations/{org_id}/customers/{id}/portal-tokens` **(Phase 4: implemented)** | `{expires_at, invoice_id?}` | `{id,customer_id,invoice_id,expires_at,token,portal_url}`; token shown once | Staff+ |
| Portal | `GET /portal/invoices` **(Phase 4: implemented)** | none | paginated visible invoices | Portal token |
| Portal | `GET /portal/invoices/{id}` **(Phase 4: implemented)** | none | invoice, balance, `active_agreement_id` | Portal token |
| Portal | `POST /portal/invoices/{id}/disputes` **(Phase 4: implemented)** | `{reason, category?, disputed_amount_paise?, expected_payment_date?}` | Dispute | Portal token |
| Portal | `POST /portal/invoices/{id}/agreements` **(Phase 4: implemented)** | `{proposed_due_date,instalments?}` plus optional `kind` and terms | proposed Agreement | Portal token |
| Disputes | `GET /organizations/{org_id}/disputes` **(Phase 4: implemented)** | filters | list | Member |
| Disputes | `GET /organizations/{org_id}/disputes/{id}` **(Phase 4: implemented)** | none | Dispute, messages, requests, documents | Member |
| Disputes | `POST /organizations/{org_id}/disputes/{id}/messages` **(Phase 4: implemented)** | `{body}` | Message | Staff+; customers use `POST /portal/disputes/{id}/messages` |
| Disputes | `POST /organizations/{org_id}/disputes/{id}/document-requests` **(Phase 4: implemented)** | `{description, due_date?}` | Document request | Staff+ |
| Disputes | `POST /organizations/{org_id}/disputes/{id}/resolve` **(Phase 4: implemented)** | `{resolution:"resolved"\|"rejected",reason}` | Dispute | Owner/admin |
| Negotiation | `GET /organizations/{org_id}/agreements` **(Phase 4: implemented)** | filters | list | Member |
| Negotiation | `POST /organizations/{org_id}/agreements/{id}/accept` **(Phase 4: implemented)** | `{}` | Agreement (alias of `/approve`) | Owner/admin |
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

## Phase 4 contract changes

All changes are additive; every Phase 1 request body above remains valid.

- `DisputeResponse.status` adds `awaiting_customer`; responses add `category`, `priority`, `raised_by_type`, `disputed_amount_paise`, `expected_payment_date`, `resolution_reason`, `resolved_at`, `last_activity_at` (staff responses also `assigned_to`, `assigned_at`, `resolved_by`).
- `AgreementResponse.status` adds `countered`, `expired`, `replaced`, `completed`; responses add `kind`, decision fields, terms and timestamps.
- `InstalmentResponse` adds `invoice_id`, `sequence`, `paid_paise`, `remaining_paise`, `status`, `paid_at`, `missed_at`.
- `DocumentRequestResponse` adds `direction`, `due_date`, `fulfilled_at`, `reviewed_at`, `review_note`.
- Portal routes authenticate with `Authorization: Bearer <portal token>` (not a JWT). Document uploads are `multipart/form-data`.
- New endpoints are listed in [phase4-payment-resolution.md](phase4-payment-resolution.md).
