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
