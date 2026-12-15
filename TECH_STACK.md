# Technology stack

- Next.js App Router, React, TypeScript, Tailwind CSS and ESLint provide the frontend.
- Python, FastAPI and Uvicorn provide the API in a modular monolith.
- PostgreSQL, SQLAlchemy 2.0 and Psycopg 3 provide database access; Alembic manages schema migrations. pgAdmin 4 may be used for administration.
- Pydantic Settings loads environment configuration; Python venv isolates dependencies.
- Pytest and HTTPX support backend tests; Ruff checks Python code.
- Razorpay payment links in Test Mode, called through HTTPX; webhooks are verified with HMAC-SHA256 and processed through a PostgreSQL outbox.
- Docker Compose runs the API, frontend, Redis and Celery worker. PostgreSQL can remain on the host through `host.docker.internal` or run in a separate optional container with a persistent volume. A one-shot Alembic service applies migrations under operator control.
- JWT and Argon2id are authentication primitives only; Redis and Celery deliver and process payment outbox events; PostgreSQL remains the durable store. Docker Compose is for local development. OpenTelemetry tracing is optional and disabled by default. Vitest and Playwright provide frontend test infrastructure.

Python dependencies are pinned in `backend/requirements.txt`; npm versions are locked in `frontend/package-lock.json`.
