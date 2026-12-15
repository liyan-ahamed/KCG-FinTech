# Backend integration

The main FastAPI service owns JWT verification, RBAC, PostgreSQL records, Alembic migrations, Razorpay webhook verification and accounting entries. Mount the ML router and override `authenticated_context` and `reconciliation_engine` through FastAPI dependency overrides. Supply a shared model loaded once on startup via the `model=` constructor argument of `HybridEngine`. Supply invoices and customer master data valid at decision time, plus dated verified payment and adjustment events. Pass the trusted business ID to the dependency context. The engine validates a request's business ID against it.

Persist confirmed allocation decisions in the backend's PostgreSQL transaction, with a unique key on `(business_id, transaction_id, invoice_id)` and a unique bank-reference import key per business. Lock invoice rows when checking available balance. The SQLite confirmation log in the standalone engine is a local prototype and is not the backend ledger. A recommendation, including a high-scoring one, is never a posted accounting entry. The backend should require accountant confirmation and then atomically post the approved allocation.

The router uses synchronous bounded batch requests of 50 and document uploads of 10 MiB. For larger batches or OCR at scale, the backend can enqueue the same service methods through its Redis and Celery workers and expose job status through its existing task system. This repository does not configure those infrastructure services. Model files and schema are under `models/supervised`; pin them together as one release and reject schema mismatches. Warm the model at application startup. Pretrained OCR weights download on first use unless provisioned into the cache during deployment.

## Entrypoints used by the backend

The backend loads ML components in-process through its own settings (`backend/app/integrations/teammate.py`), validates every result and falls back to its rule-based engines when a component is missing or misbehaves. `cashbridge_ml.backend_adapters` implements its three contracts:

| Backend setting | Value | Contract |
|---|---|---|
| `RECONCILIATION_MODEL_ENTRYPOINT` | `cashbridge_ml.backend_adapters:build_matcher` | `recommend(MatchInput) -> MatchResult` (ranked single-invoice and same-customer bundle candidates, XGBoost scores, never calibrated, always manual review) |
| `DUPLICATE_DETECTOR_ENTRYPOINT` | `cashbridge_ml.backend_adapters:build_duplicate_detector` | `detect(target, others) -> [{invoice_id, score, factors}]` (TF-IDF + RapidFuzz) |
| `DOCUMENT_EXTRACTOR_ENTRYPOINT` | `cashbridge_ml.backend_adapters:build_document_extractor` | `extract(bytes, content_type, document_type) -> {fields, confidence}` (embedded PDF text, PaddleOCR for scans) |

`RECONCILIATION_MODEL_PATH` may point at a copy of `models/supervised`; empty means this repository's directory (or `CASHBRIDGE_ML_MODEL_DIR`). Install with `pip install -e ../ml-engine` into the backend's Python 3.12 virtual environment. Features are computed by the same `pair_features` code used in training; clues the backend cannot supply are passed as missing values rather than guessed. `backend/tests/test_ml_engine_integration.py` checks all three through the backend's validators.
