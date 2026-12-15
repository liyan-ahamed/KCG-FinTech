# Technology stack

- Next.js App Router, React, TypeScript, Tailwind CSS and ESLint provide the frontend.
- Python, FastAPI and Uvicorn provide the API in a modular monolith.
- PostgreSQL, SQLAlchemy 2.0 and Psycopg 3 provide database access; Alembic manages schema migrations. pgAdmin 4 may be used for administration.
- Pydantic Settings loads environment configuration; Python venv isolates dependencies.
- Pytest and HTTPX support backend tests; Ruff checks Python code.
- Razorpay is reserved for future integration; no payment code is present.

Python dependencies are pinned in `backend/requirements.txt`; npm versions are locked in `frontend/package-lock.json`.
