# Project structure

- `frontend/src/app/` — Next.js App Router status page and layout.
- `backend/app/api/` — HTTP routes; `core/` — application settings; `db/` — engine and declarative metadata.
- `backend/app/models/`, `schemas/`, `services/`, `repositories/` — reserved for future modular monolith features.
- `backend/app/integrations/razorpay/` — reserved for future integration, with no payment implementation.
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

## Phase 4 backend additions

- `backend/app/api/v1/` — `/api/v1` routers: `resolution.py` (staff disputes), `negotiation.py` (agreements, instalments, payment links, portal tokens), `portal.py` (customer portal), `notifications.py`.
- `backend/app/services/` — `disputes.py`, `negotiation.py`, `instalments.py`, `payment_links.py`, `notifications.py`, `reminders.py`, `portal.py`, `documents.py`, `common.py` (errors, audit).
- `backend/app/integrations/razorpay/client.py` — Payment Links client; `backend/app/tasks.py` — Celery reminder and email tasks.
- Revision `4c2d9e7a1b30` extends disputes, agreements, instalments, links and portal tokens and adds `notifications` and `notification_preferences`.
- `docs/phase4-payment-resolution.md` — workflows, statuses and endpoint reference for the frontend.
