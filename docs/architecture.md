# Infrastructure architecture

CashBridge is a modular monolith: the stateless FastAPI process can scale horizontally behind a load balancer. PostgreSQL is the durable source of truth; Redis is a broker, not a system of record. Alembic owns schema changes. Neither API startup nor worker startup runs migrations. Celery is configured but has no business tasks. The existing PostgreSQL installation remains separate from the optional Compose database.

## Future webhook pipeline — design only

1. Verify Razorpay's signature using the exact raw request bytes and the configured webhook secret before trusting content. Reject invalid signatures.
2. In one PostgreSQL transaction persist the event and an outbox record, enforcing a unique provider and provider event ID. Acknowledge only after commit. Duplicates return a safe acknowledgment.
3. A database-backed dispatcher claims pending outbox records with locking and publishes to Celery. Recover and republish records when acknowledgment is uncertain; use Redis only for delivery, never as the sole event store.
4. Workers use bounded retries with exponential backoff and jitter. Record attempts, failures and a dead-letter state in PostgreSQL. Controlled, audited replay must reuse the same event identity.
5. Make processing idempotent with database constraints and transactionally recorded outcomes. Update related payment and invoice records atomically in one transaction. Serialize competing operations and apply provider version/time/state transition rules so out-of-order events cannot undo newer state; reconcile ambiguous events against the provider.

No webhook endpoint, event table, outbox dispatcher or payment processing exists yet. Add and review migrations and tests before enabling this design.
