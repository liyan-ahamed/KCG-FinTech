# Future production architecture

This is a **plan**, not a description of anything deployed. Today CashBridge runs only as a local Docker Compose stack (one API container, one Celery worker, one beat scheduler, Redis, optional PostgreSQL container). No cloud resources, managed services or production pipeline exist.

## Current vs. planned

| Concern | Current (implemented) | Planned production |
|---|---|---|
| API | One FastAPI container; stateless except dispute document files | 2+ stateless replicas per availability zone behind an HTTPS load balancer / ingress |
| Load balancing | None (direct port 8000 on localhost) | Managed L7 load balancer, health checks on `/health/ready`, TLS termination, WAF and rate limits for auth, portal and webhook routes |
| Availability | Single host | Replicas across at least two availability zones in one India region; worker pool also multi-zone |
| Database | PostgreSQL 16 container or host install, manual backups | Managed PostgreSQL with synchronous standby and automatic failover, point-in-time recovery, encrypted backups with tested restores, private networking, least-privilege roles (separate migration role) |
| Migrations | Opt-in `migrate` Compose task | Single release job in a controlled deployment workflow with approvals and a concurrency lock; never on replica startup |
| Redis / Celery | Redis container (AOF), one worker, one beat | Managed, authenticated, TLS Redis with replication; autoscaled workers; exactly one beat (leader-elected or managed scheduler). Redis stays a broker; PostgreSQL outbox stays the source of truth |
| Files | Local volume for dispute documents | Encrypted object storage in the same region, private buckets, signed short-lived URLs, malware scanning |
| Secrets | Ignored `.env` files | Cloud secrets manager with rotation; workload identity; no secrets in images or CI logs |
| Observability | JSON logs with request/correlation IDs; optional OpenTelemetry (off) | Central log store with retention and PII controls; OpenTelemetry traces and metrics (FastAPI, SQLAlchemy, Celery); alerts on readiness, outbox lag, dead letters, webhook signature failures, error rate |
| ML | Interface only (`integrations/matching.py`) | Separate inference service behind the same pure-data contract, scaled independently, versioned models, results always routed to human review |

## Region and regulation

Host in an India region (for example Mumbai, with a second Indian region for disaster recovery once available from the chosen provider) and keep backups, logs and third-party processors' data flows in scope. **Hosting in India does not by itself establish regulatory compliance.** Before launch, obtain a legal assessment of at least:

- **RBI**: whether any activity (payment aggregation, collection on behalf of others, lending or invoice financing) requires authorisation or a regulated partner; RBI storage-of-payment-system-data requirements for any payment data held; outsourcing and IT governance directions if operating with a regulated entity; digital lending guidelines if real financing is ever offered (financing today is simulation only).
- **DPDP Act 2023 and Rules**: lawful purpose and notice, consent where required, data minimisation and retention limits, breach notification, data principal rights, processor contracts, and cross-border transfer restrictions.
- **RBI FREE-AI framework (2025)** and the **NIST AI Risk Management Framework (AI RMF 1.0)** for the reconciliation and OCR models: governance and accountability, documented intended use, evaluation on representative (not only synthetic) data, bias and drift monitoring, explainability of recommendations, human oversight (already enforced: no automatic financial writes), incident handling and model change control.
- Applicable tax/GST invoicing rules and Razorpay's merchant terms.

## Scaling the ML component

Keep the `MatchInput` / `MatchResult` contract stable and versioned. The API calls the model service over a private network with a timeout and falls back to rule-based matching or "manual review only" when it is unavailable. Model version is stored with every recommendation; accountant decisions are stored separately and can feed evaluation, never automatic balance changes.
