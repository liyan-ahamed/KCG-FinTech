# CashBridge — Phase 0

Infrastructure only: no business features, authentication, AI, invoices or payments are implemented.

## Prerequisites

Python 3.12, Node.js (compatible with the Next.js version in `frontend/package.json`), npm, and an existing PostgreSQL installation. pgAdmin 4 is optional for inspecting the database. Do not put secrets in source control.

## Backend (PowerShell)

```
cd backend
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
```

Edit `.env`: set `DATABASE_URL` to `postgresql+psycopg://USERNAME:PASSWORD@HOST:PORT/DATABASE_NAME` using an existing PostgreSQL database and user. Percent-encode special characters in the username and password. The application starts without it, but the database health check returns 503. Set `FRONTEND_URL` to the exact frontend origin if different. Razorpay test credentials and webhook secret can be added later; they are unused in this phase. Never commit `.env`.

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

Run commands from `backend`. After configuring the database, use `.\.venv\Scripts\python.exe -m alembic current` to verify connectivity and `.\.venv\Scripts\python.exe -m alembic upgrade head` to apply existing revisions. No schema revisions or business tables are created in Phase 0. For future changes, import models in `app/models/__init__.py`, create a revision with `alembic revision --autogenerate -m "description"`, review it, then apply it with `alembic upgrade head`. All schema changes must use reviewed Alembic migrations.

## Checks

From `backend`: `.\.venv\Scripts\python.exe -m pytest` and `.\.venv\Scripts\python.exe -m ruff check .`. From `frontend`: `npm.cmd run lint` and `npm.cmd run build`.
