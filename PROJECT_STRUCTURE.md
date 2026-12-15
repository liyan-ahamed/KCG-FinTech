# Project structure

- `frontend/src/app/` — Next.js App Router status page and layout.
- `backend/app/api/` — HTTP routes; `core/` — application settings; `db/` — engine and declarative metadata.
- `backend/app/models/`, `schemas/`, `services/`, `repositories/` — reserved for future modular monolith features.
- `backend/app/integrations/razorpay/` — Test Mode REST client and webhook signature verification.
- `backend/alembic/` — migration environment and revisions; `tests/` — backend tests.
- `.env.example` files describe configuration; local `.env` files are ignored.
- `docker-compose.yml`, per-service Dockerfiles and `.dockerignore` files define a development container topology.
- The root ignored `.env` supplies Compose values; the `migrate` service is an optional one-shot task. The `localdb` profile adds a separate PostgreSQL container without publishing port 5432.
- `backend/app/core/security.py` and `api/dependencies.py` provide authentication primitives; `worker.py` configures Celery. `docs/` contains architecture, security, deployment and responsible AI plans.
- `.github/workflows/` contains CI and an intentionally disabled deployment placeholder.

## Phase 1 backend additions

- `backend/app/models/business.py` defines 30 SQLAlchemy business tables; revision `6741fdec40c9` creates them and `2fbf5918aa8c` strengthens tenant foreign keys.
- `backend/app/schemas/business.py` contains Pydantic request and response contracts; `backend/app/services/allocations.py` contains locked financial allocation and adjustment operations.
- `backend/app/integrations/matching.py` is the ML recommendation interface. `backend/scripts/seed_demo.py` is an optional fictional seed. `backend/scripts/phase1_migration.py` verifies the isolated test database.
- `docs/api-contract-v1.md` is the frontend endpoint contract. No Phase 1 business endpoints are registered yet.

## Phase 3 payment additions

- `backend/app/api/v1/` — staff payment routes, customer portal payment routes and `POST /api/v1/webhooks/razorpay`.
- `backend/app/services/` — `payment_links.py`, `webhooks.py`, `outbox.py`, `payment_processing.py`, `receipts.py`, `balances.py`, `audit.py`. `backend/app/tasks.py` holds the Celery outbox tasks.
- Revision `8d8c73136099` adds link, payment, outbox and webhook columns plus `payment_refunds` and `payment_receipts`.
- `backend/scripts/` — `razorpay_check.py`, `razorpay_live_test.py`, `send_signed_webhook.py` (simulated events), `outbox_admin.py`. Signed fixture templates are in `backend/tests/fixtures/razorpay/`.
