# Project structure

- `frontend/src/app/` — Next.js App Router status page and layout.
- `backend/app/api/` — HTTP routes; `core/` — application settings; `db/` — engine and declarative metadata.
- `backend/app/models/`, `schemas/`, `services/`, `repositories/` — reserved for future modular monolith features.
- `backend/app/integrations/razorpay/` — reserved for future integration, with no payment implementation.
- `backend/alembic/` — migration environment and revisions; `tests/` — backend tests.
- `.env.example` files describe configuration; local `.env` files are ignored.
