# Infrastructure architecture

CashBridge is a modular monolith: the stateless FastAPI process can scale horizontally behind a load balancer. PostgreSQL is the durable source of truth; Redis is a broker, not a system of record. Alembic owns schema changes. Neither API startup nor worker startup runs migrations. Celery runs the payment outbox tasks and the Phase 4 reminder and email tasks (`app/tasks.py`); a single `beat` service schedules the outbox dispatcher, reminders and email delivery. The existing PostgreSQL installation remains separate from the optional Compose database.

## Webhook pipeline — implemented in Phase 3

1. Verify Razorpay's signature using the exact raw request bytes and the configured webhook secret before trusting content. Reject invalid signatures.
2. In one PostgreSQL transaction persist the event and an outbox record, enforcing a unique provider and provider event ID. Acknowledge only after commit. Duplicates return a safe acknowledgment.
3. A database-backed dispatcher claims pending outbox records with locking and publishes to Celery. Recover and republish records when acknowledgment is uncertain; use Redis only for delivery, never as the sole event store.
4. Workers use bounded retries with exponential backoff and jitter. Record attempts, failures and a dead-letter state in PostgreSQL. Controlled, audited replay must reuse the same event identity.
5. Make processing idempotent with database constraints and transactionally recorded outcomes. Update related payment and invoice records atomically in one transaction. Serialize competing operations and apply provider version/time/state transition rules so out-of-order events cannot undo newer state; reconcile ambiguous events against the provider.

Implemented by `app/api/v1/webhooks.py`, `app/services/{webhooks,outbox,payment_processing}.py` and `app/tasks.py`; see [payments-razorpay.md](payments-razorpay.md).

## Phase 1 entity relationships

```mermaid
erDiagram
  organizations ||--o{ organization_memberships : has
  users ||--o{ organization_memberships : joins
  organizations ||--o{ customers : owns
  organizations ||--o{ suppliers : owns
  customers ||--o{ invoices : billed
  invoices ||--o{ invoice_items : contains
  invoices ||--o{ financial_adjustments : adjusts
  invoices ||--o{ payment_allocations : receives
  payments ||--o{ payment_allocations : funds
  invoices ||--o{ disputes : concerns
  disputes ||--o{ dispute_messages : contains
  disputes ||--o{ document_requests : requests
  invoices ||--o{ payment_agreements : negotiates
  payment_agreements ||--o{ instalment_schedules : schedules
  bank_statement_imports ||--o{ bank_transactions : contains
  bank_transactions ||--o{ reconciliation_recommendations : suggests
  bank_transactions ||--o{ reconciliation_decisions : records
  suppliers ||--o{ financial_obligations : owed
  financing_requests ||--o{ simulated_financing_offers : returns
```

Every business record has `organization_id`; composite foreign keys guard the main invoice, payment, dispute and reconciliation paths. User membership must also be checked in service and API queries. This is application-level tenant isolation, not PostgreSQL row-level security. Portal and refresh tokens store hashes only. All monetary columns contain integer INR paise; balances are derived from invoice total, active allocations and approved adjustments. Corrections retain prior rows through reversed allocations, adjustment states and reconciliation decisions. Audit logs record actors and before/after states.

## Workflow rules

| Workflow | Authorized actor and transitions | Records and balance effect |
|---|---|---|
| Invoice | Staff creates draft; staff/admin issues after item total validation; admin voids only after financial review. `draft → issued → void` (draft may void). | Invoice and items. Issuance sets `issued_at`; no balance is stored. Void must not silently erase allocations. |
| Partial/full payment | Accountant confirms bank/UPI; cash needs explicit accountant approval. Razorpay confirmation follows verified webhook. `pending → confirmed/failed`, `confirmed → refunded` with reversal handling. | Payment can fund several invoice allocations; invoice can receive many payments. Locked allocation validates both remaining amounts. |
| Razorpay webhook | System verifies raw body signature, deduplicates provider event ID and persists event plus outbox atomically; worker processes idempotently. | Event, outbox, payment, allocations and audit. Duplicate event is acknowledged without repeating financial writes. Implemented in Phase 3. |
| External bank/UPI | Accountant records transaction or imported statement, confirms payment, then allocates. | Bank transaction fingerprint and external ID prevent duplicate import; confirmed payment and allocation update derived balance. |
| Cash/cheque | Staff records pending cash (voucher) or cheque; a different finance member approves cash; cheques confirm only when matched to a bank credit. | Pending payment has no balance effect. Cash ledger entries (`cash_payment`, deposits as internal transfers), receipts, audit. See [phase5-reconciliation.md](phase5-reconciliation.md). |
| Dispute/documents | Customer portal opens a categorized resolution request; staff assign, message, upload and request documents or information; owner/admin resolves/rejects with a reason. `open → reviewing ⇄ awaiting_customer → resolved/rejected`. | Dispute, messages (incl. system events), document requests (both directions), stored documents, audit. No balance change; credits use the adjustment approval flow. |
| Negotiation/instalments | Either party proposes or counters (extension, instalments, commitment; business-only early discount). Active only when the customer accepts and an owner/admin approves. `proposed → accepted/rejected/countered/expired/cancelled`, `accepted → completed/replaced/cancelled`. | One row per proposal (chain preserved), one active agreement per invoice, instalment rows fulfilled from allocations, conditional discount adjustment. Invoice total and due date never change. See [phase4-payment-resolution.md](phase4-payment-resolution.md). |
| Reconciliation | CSV import (mapping, account-scoped fingerprints, settlement/deposit classification); rule engine or teammate model suggests; accountant confirms/corrects/rejects; customer-reported payments are verified only against bank credits. | Import, transactions, recommendations, append-only labelled decisions, payment/allocations, external payment submissions. Confirmation uses the locked allocation service. See [phase5-reconciliation.md](phase5-reconciliation.md). |
| ML recommendations | Model consumes read-only features and returns candidate sets, scores, factors, version and manual-review flag; output validated, rule-based fallback with reason. | Recommendation only; no direct financial writes. See `backend/app/integrations/matching.py`. |
| Documents/three-way | Upload → OCR (or manual entry) → human verify → apply one draft record; PO, goods receipts and supplier invoice compared. | Extractions separate from records; three-way checks set or lift a payment hold only. |
| Working capital | Member views an as-of calculation from cash ledger, outstanding invoices and planned obligations. | Read-only calculation; no cached balance authority. |
| Financing | Admin requests a simulation for an eligible issued invoice. | Request and simulated offer; no lender transaction or cash ledger entry. |

`app/services/transitions.py` defines legal lifecycle edges. Phase 2 registers `/api/v1` routes for auth, organizations, memberships, customers, suppliers, invoices, the customer portal and audit-log reads (`app/api/v1/`). Invoice issuance and voiding use these transitions inside locked transactions with audit records. Invoices are `receivable` (customer) or `payable` (supplier); amounts are computed in `app/services/invoices.py`. Payment, adjustment, dispute, agreement, reconciliation, dashboard and financing endpoints remain planned. See [the frontend contract](api-contract-v1.md) and [the OpenAPI specification](openapi.json).
