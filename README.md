# CashBridge — Phase 2 core business APIs

The backend includes business database models, Pydantic schemas, reviewed migrations, financial allocation services and versioned `/api/v1` routes for authentication, organizations, memberships, customers, suppliers, invoices, the customer portal and audit logs. See [the frontend API contract](docs/api-contract-v1.md) and [the OpenAPI specification](docs/openapi.json). Payments (Razorpay), disputes, reconciliation and financing routes remain planned. Frontend functionality and ML training are separate team work.

## Prerequisites

Python 3.12, Node.js (compatible with the Next.js version in `frontend/package.json`), npm, and an existing PostgreSQL installation. pgAdmin 4 is optional for inspecting the database. Do not put secrets in source control.

## Backend (PowerShell)

```
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Edit `.env`: set `DATABASE_URL` to `postgresql+psycopg://USERNAME:PASSWORD@HOST:PORT/DATABASE_NAME` using your PostgreSQL database and user. Percent-encode special characters in the username and password. Set a unique `JWT_SIGNING_SECRET` of at least 32 characters and the exact `FRONTEND_URL`. Razorpay credentials remain local secrets. Each teammate copies the tracked `.env.example` and receives needed credential values through a private channel; actual `.env` files are ignored by Git.

```
.\.venv\Scripts\python.exe -m uvicorn app.main:app --reload
```

API: http://localhost:8000/health and http://localhost:8000/health/db; docs: http://localhost:8000/docs. The DB endpoint issues `SELECT 1` and returns 503 when unavailable.

## Frontend

```
cd frontend
Copy-Item .env.example .env.local
npm.cmd ci
npm.cmd run dev
```

Open http://localhost:3000. Set `NEXT_PUBLIC_API_URL` in `.env.local` if necessary; restart the frontend after changing it. This URL is public browser configuration and must never contain secrets.

## Migrations

Run commands from `backend`. After configuring the database, use `.\.venv\Scripts\python.exe -m alembic current` to verify connectivity and `.\.venv\Scripts\python.exe -m alembic upgrade head` to apply revisions `6741fdec40c9`, `2fbf5918aa8c`, `574a895d6b9b` (Phase 2 business APIs) `8d8c73136099` (Phase 3 payments) and `4c2d9e7a1b30` (Phase 4 resolution and negotiation). These create the business tables without resetting data. `python scripts/phase1_migration.py verify` (with `PYTHONPATH=.`) applies all revisions to the isolated test database and runs the drift check. For future changes, import models in `app/models/__init__.py`, generate and review a revision, then apply it with `alembic upgrade head`.

## Checks

From `backend`: `.\.venv\Scripts\python.exe -m pytest` and `.\.venv\Scripts\python.exe -m ruff check .`. Database tests use the isolated database named by `CASHBRIDGE_TEST_DATABASE` (default `cashbridge_phase1_test_20261215`, created by the verify script) and roll back everything. Regenerate the OpenAPI file with `python scripts/export_openapi.py`. From `frontend`: `npm.cmd run lint` and `npm.cmd run build`.

## Infrastructure upgrade

The existing `backend/.env` is preserved. Add the missing values shown in `backend/.env.example`; generate a unique JWT secret of at least 32 characters before using token utilities. Configure Redis and Celery URLs for your installation. `/health` is liveness; `/health/ready` checks PostgreSQL and Redis and returns 503 if either is unavailable. `/health/db` remains available. Start Uvicorn with `--no-access-log` to avoid logging request URLs. Start a local Celery worker from `backend` with `.\.venv\Scripts\python.exe -m celery -A app.worker:celery_app worker --pool=solo --loglevel=INFO` (the solo pool is intended for Windows development). Redis must be running first. Run exactly one scheduler with `.\.venv\Scripts\python.exe -m celery -A app.worker:celery_app beat --loglevel=INFO`; it dispatches and recovers payment outbox events (Compose starts it as the `beat` service).

For Compose, copy the root `.env.example` to root `.env` and configure `DATABASE_URL` and `JWT_SIGNING_SECRET` without altering `backend/.env`. To use the existing host PostgreSQL, use `host.docker.internal` as host, ensure PostgreSQL permits the container connection, and run `docker compose up --build`. To use a separate container database, set `POSTGRES_PASSWORD`, set `DATABASE_URL` with host `postgres` and matching credentials, then run `docker compose --profile localdb up --build`. The container database has its own named volume and publishes no host PostgreSQL port. Percent-encode special characters in URL credentials. No migrations run at startup; after the database is ready, run `docker compose run --rm backend alembic upgrade head` once. Never run destructive volume cleanup against existing data.
The dedicated migration task is `docker compose --profile tools run --rm migrate`. It is opt-in and never starts with API replicas. Set `BACKEND_PORT` and `FRONTEND_PORT` in root `.env` if local ports are occupied; set `NEXT_PUBLIC_API_URL` to the matching browser-visible API URL before building the frontend. Use `docker compose down` to stop containers while retaining database and Redis volumes. Docker Desktop must be running for build and startup.

Frontend tests: `npm.cmd run test`, `npm.cmd run typecheck`, and `npx.cmd playwright install chromium` followed by `npm.cmd run test:e2e`. See [architecture](docs/architecture.md), [security](docs/security.md), [deployment](docs/deployment.md), and [responsible AI](docs/responsible-ai.md). Phase 3 adds Razorpay Test Mode payment links, customer portal payment APIs, the signed webhook endpoint and the PostgreSQL outbox processed by Celery: see [payments and webhooks](docs/payments-razorpay.md). Dispute, reconciliation and financing routes and deployment remain planned.

## Phase 7 integration

Module status, the end-to-end demo runbook (fictional seed: `python -m scripts.seed_demo`), frontend integration notes and verification results are in [phase7-integration.md](docs/phase7-integration.md). Reconciliation, ML/OCR, dashboard and financing modules (Phases 5 and 6) are not yet integrated. The planned production topology and regulatory assessment items are in [production-architecture.md](docs/production-architecture.md); nothing is deployed.
