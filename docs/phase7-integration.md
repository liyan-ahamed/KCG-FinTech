# Phase 7 — backend integration status and runbook

Verified on 2026-12-15 against `main` at `8f861f4` (Phases 1–4 merged) plus the Phase 7 changes in this branch. Phase 5 (reconciliation, ML, OCR) and Phase 6 (financial intelligence, financing) were still being developed on separate branches and are **not** included. Nothing below claims functionality those phases will add.

## 1. Module status

Legend: **Verified** = implemented, covered by passing automated tests and checked against a running stack. **Partial** = some parts exist. **Unavailable** = no API or service in this codebase yet (tables reserved in the Phase 1 schema may exist).

| Module | Status | Evidence / notes |
|---|---|---|
| Authentication and JWT | Verified | Access + refresh tokens, issuer/audience/expiry/jti required, refresh rotation with family revocation on reuse (`services/auth.py`, `test_security.py`, `test_api_phase2.py`) |
| Organizations and RBAC | Verified | Roles owner/admin/accountant/staff/auditor (`core/roles.py`); membership checked in PostgreSQL per request; non-members get 404 |
| Customers and suppliers | Verified | CRUD, archive/restore, per-party invoice lists |
| Invoice management | Verified | Draft → issued → void, line items, tax in basis points, unique number per organization |
| Customer portal | Verified | Hashed, expiring, revocable invoice- or customer-scoped tokens in `X-Portal-Token` |
| Razorpay payment links | Verified (Test Mode, simulated in tests) | Link create/reuse/cancel/sync. No Razorpay keys were available in this environment, so no live Test Mode checkout was run here |
| Full and partial payments | Verified | `accept_partial` links; locked allocation; overpayment kept unapplied for review |
| Persistent webhook processing | Verified | Signature checked on raw bytes; event + outbox committed before 204; duplicates return `X-CashBridge-Webhook: duplicate` |
| Redis and Celery workers | Verified | Live Compose run: worker processed outbox; event accepted during a Redis outage was processed after Redis returned |
| Payment resolution (disputes) | Verified | Staff and portal dispute workflows, document requests (Phase 4 tests) |
| Payment negotiation | Verified | Extension, instalment, commitment, early-discount proposals; counter/approve/reject |
| Instalment schedules | Verified | Instalment payment links, settlement by webhook, stale-link retirement |
| External payment reporting (customer-reported transfer) | Unavailable | No portal route to report an external transfer. Expected from Phase 5 |
| Bank statement reconciliation | Unavailable | Tables `bank_statement_imports`, `bank_transactions`, `reconciliation_*` exist; no import/match API. Phase 5 |
| Cash and cheque payments | Unavailable | `payments.method` allows `cash`, `bank`, `upi`; no staff route records them and `cheque` is not an allowed method. `cash_ledger` table unused. Phase 5 |
| ML reconciliation integration | Partial | Only the pure-data interface `integrations/matching.py` (always requires manual review). No model artifact, loader or endpoint. Phase 5 |
| OCR document extraction | Unavailable | Phase 5 |
| Duplicate invoice detection | Partial | Database uniqueness of invoice number per organization only; no similarity detection. Phase 5 |
| Three-way invoice verification | Unavailable | No purchase order or goods receipt model. Phase 5 |
| Financial dashboard | Unavailable | Phase 6 |
| Working capital rescue | Unavailable | `financial_obligations` table exists; no service. Phase 6 |
| Financial simulation | Unavailable | Phase 6 |
| Simulated invoice financing | Unavailable | `financing_requests`, `simulated_financing_offers` tables exist; no service. Phase 6 |
| Audit logs | Verified | Written in the same transaction as business changes; secret-named fields refused; `GET /organizations/{org_id}/audit-logs` (owner/admin/auditor) |

## 2. End-to-end demonstration

### Steps 1–6 (available now)

`backend/tests/test_phase7_lifecycle.py` runs these through the public HTTP API: Rs 1,00,000 invoice → portal → Rs 30,000 partial payment via a **locally signed simulated** webhook processed through the outbox → outstanding Rs 70,000 → duplicate and re-sent events create no second payment or allocation → customer instalment request → business approval → cross-organization access refused → audit entries present.

For a live demonstration:

1. Start the stack (section 7) and apply migrations.
2. Seed fictional data (idempotent; re-running changes nothing):
   ```bash
   docker compose exec -e CASHBRIDGE_DEMO_PASSWORD backend python -m scripts.seed_demo --portal-token
   ```
   Set `CASHBRIDGE_DEMO_PASSWORD` (12+ characters) in your shell first; it is never stored in Git. This creates organization `cashbridge-fictional-demo` (flagged `is_demo`), users `demo-owner@cashbridge.example` (owner) and `demo-accountant@cashbridge.example` (accountant), customer *Blue Lotus Retail (Fictional)*, supplier *Riverbend Packaging (Fictional)* and issued invoice `DEMO-2026-0100` for Rs 1,00,000. `--portal-token` prints a 7-day portal URL once.
3. Customer opens the portal URL and requests a payment link (`POST /api/v1/portal/invoices/{id}/payment-link`).
4. Pay Rs 30,000 on the Razorpay **Test Mode** hosted page (requires `rzp_test_` keys and a webhook pointed at the backend, e.g. via a tunnel). Without keys, use `scripts/send_signed_webhook.py`, which is clearly labelled **SIMULATED** and is not a Razorpay delivery.
5. Customer proposes an instalment plan (`POST /api/v1/portal/invoices/{id}/agreements`); the owner approves (`POST /api/v1/organizations/{org_id}/agreements/{id}/approve`).

### Steps 7–14 (blocked)

Customer-reported external transfer, bank statement import, reconciliation recommendation and confirmation (Rs 70,000 → Rs 50,000), dashboard, working capital shortage and recovery strategies, and simulated financing all depend on Phase 5 and Phase 6. The seed deliberately creates no bank transactions, ledger or financing rows so those phases own their data.

### Data provenance

| Source | How it is marked |
|---|---|
| Genuine Razorpay Test Mode payment | `payments.provider = 'razorpay'`, `verification_source` set by webhook/API verification, real `pay_…` id from Razorpay |
| Simulated webhook (tests, `send_signed_webhook.py`) | Signed with a local secret; IDs used in demos are `…_SIMULATED…`; never sent by Razorpay |
| Fictional seed data | Organization `is_demo = true`, names suffixed "(Fictional)", `.example` emails |
| Synthetic bank transactions, simulated financing | Not created by this phase |

## 3. Frontend integration

- **Base URL**: `http://localhost:8000` locally (`BACKEND_PORT`), all business routes under `/api/v1`. Interactive docs at `/docs`; the committed spec is [`docs/openapi.json`](openapi.json) (111 operations; regenerate with `python -m scripts.export_openapi` from `backend/`).
- **Auth**: `POST /api/v1/auth/login` → `{access_token, refresh_token, expires_in}`; send `Authorization: Bearer <access_token>`. Access tokens last 15 minutes by default; on 401 call `POST /api/v1/auth/refresh` with `{refresh_token}` and replace **both** tokens (refresh tokens rotate; reusing an old one revokes the session family).
- **Portal**: read the token from `location.hash` (`#token=…`) and send `X-Portal-Token`. Never put it in a query string.
- **Money**: integer INR **paise** everywhere (`10000000` = Rs 1,00,000). Format on the client; never send floats.
- **Errors**: `{"detail": "…"}`; 422 validation errors carry FastAPI's `detail` list; 409 for conflicts and financial safeguards; 404 for resources outside the caller's organization or portal scope.
- **Pagination**: `{items, next_cursor}`; pass `cursor` and `limit` (1–200, default 50).
- **CORS**: only origins in `CORS_ALLOWED_ORIGINS` (default `http://localhost:3000`), credentials allowed; `X-Request-ID` and `X-Correlation-ID` are exposed. Send your own `X-Correlation-ID` (letters, digits, `._:-`, up to 128) to trace a request end to end.
- **Payment status refresh**: after the hosted Razorpay page returns, poll `GET /api/v1/portal/invoices/{id}/payment-status` (or the staff `/balance`) every few seconds for up to about a minute. The callback URL is never proof of payment; only verified webhook/API data changes balances.
- **Known contract gaps**: `GET /organizations/{org_id}/payments` is typed as a generic object in OpenAPI (shape documented in `api-contract-v1.md`). Dashboard, reconciliation and financing response structures do not exist yet.

## 4. ML integration

No ML model, artifact, evaluation report or inference service has been delivered to this branch. Only the interface contract in `backend/app/integrations/matching.py` exists: `MatchInput` (transaction, candidate invoices, customer features, payment history) → `MatchResult` (ranked multi-invoice candidates with scores 0–1, factors, `model_version`), and a validator that rejects any result with `requires_manual_review = false`. Model loading, preprocessing consistency, no-match behaviour, rule-based fallback, OCR validation and duplicate detection could therefore not be verified. **No accuracy, precision, recall or F1 figures are reported**; any metrics must come from the ML teammate's evaluation, with synthetic-dataset limitations stated alongside.

## 5. Security audit summary

Verified by tests and inspection: organization membership enforced in database queries; role sets in `core/roles.py`; JWT expiry, issuer, audience and type enforced; refresh rotation and reuse revocation; Argon2id password hashing (`argon2-cffi` `PasswordHasher`); portal tokens stored as HMAC hashes, expiring and revocable; webhook HMAC-SHA256 over raw bytes, constant-time compare; unique provider payment id and unique provider event id; row locks on invoices during allocation (concurrency tests); overpayment held unapplied for review; refunds reverse allocations; audit rows commit with business changes and refuse secret-named fields; JSON logs drop third-party message text and never log bodies, tokens or URLs (`--no-access-log`).

Secrets: `.env` files are ignored by Git and by both Docker build contexts (`.dockerignore`); a scan of tracked files and full history found no Razorpay keys, private keys or credential URLs (only the obvious test value `rzp_test_fakefakefake`). The backend image contains `app`, `alembic`, `scripts` only (no tests or env files).

## 6. Reliability

- API replicas keep no session state: JWTs are stateless; refresh tokens, portal tokens, events and outbox live in PostgreSQL.
- **Exception**: Phase 4 dispute documents are stored on a local filesystem path (`DOCUMENT_STORAGE_DIR`, a named volume in Compose). Multiple replicas on one host share the volume; multi-host deployment needs object storage (see production architecture).
- Webhook events are committed before acknowledgment; the outbox dispatcher re-publishes after Redis/Celery failures (verified live by stopping Redis); retries are bounded with backoff and a dead-letter state; processing is idempotent on database constraints.
- Structured JSON logs with `request_id` and `correlation_id`; `/health` (liveness), `/health/ready` (PostgreSQL + Redis), `/health/db`.

## 7. Running it

From the repository root, with Docker running:

```bash
cp .env.example .env
```

Set `POSTGRES_PASSWORD`, `JWT_SIGNING_SECRET` (32+ random characters), `RAZORPAY_WEBHOOK_SECRET` and `DATABASE_URL=postgresql+psycopg://cashbridge:<POSTGRES_PASSWORD>@postgres:5432/cashbridge` in `.env` (or point `DATABASE_URL` at an existing PostgreSQL via `host.docker.internal`).

```bash
docker compose --profile localdb up -d --build postgres redis
```

```bash
docker compose --profile localdb --profile tools run --rm migrate
```

```bash
docker compose --profile localdb up -d --build backend worker beat frontend
```

```bash
curl http://localhost:8000/health/ready
```

Stop with `docker compose down` (volumes are retained; never use `-v` on real data). Migrations run only through the `migrate` task, never on API startup. Database revision: `4c2d9e7a1b30` (head).

## 8. Verification results (this run)

- Backend tests: 146 passed, 0 failed (144 existing + Phase 7 lifecycle + correlation-ID test).
- Ruff: clean. `alembic check`: no drift. `pip check`: no conflicts. `pip-audit`: no known vulnerabilities.
- Compose (localdb profile): postgres, redis, backend, worker healthy; beat running (its inherited API healthcheck was wrong and is now disabled); migration task applied to head.
- Docker images were built in a sandbox whose TLS proxy required an extra CA during `pip install`; the committed Dockerfile is unchanged and is built by CI.
