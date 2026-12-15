# Limits and unresolved production work

- All measured transaction and document records are synthetic. The small document checks include three scans of one invoice and three duplicate comparisons. Their perfect fixture scores are not estimates of production accuracy.
- The existing FastAPI backend is absent from this workspace. JWT verification, RBAC, PostgreSQL records, Alembic migrations, Redis, Celery, Razorpay webhook verification and accounting updates remain backend-owned integration work. The standalone API adapter returns 503 for business routes until its auth and data dependencies are overridden.
- The SQLite log in `HybridEngine` records demo confirmations and import fingerprints. Production confirmations need the backend's PostgreSQL transaction, row locking, access control and audit process.
- Date-only verified records become available to features the next day. Real deployments need actual posting timestamps and time-aware customer master records.
- A bank transaction with weak evidence, a bundle outside the bounded search, or an absent true invoice may remain unallocated. The subset search examines up to 15 ranked invoices and combinations of at most three.
- OCR field extraction uses explicit labels and a simple line-item pattern. Complex layouts, tables, handwritten notes and low-quality scans need more evaluation and may require review. OCR recognition confidence describes text recognition, not certainty that a financial field was interpreted correctly.
- PaddleOCR pretrained models download on first use unless provisioned in the service cache. CPU OCR is several seconds per scanned page in the measured demo.
- The model scores are uncalibrated. Every suggested allocation requires an accountant, and even a deterministic match is a recommendation until the backend posts it.
- No production claim follows from the measured synthetic scores. Real-world validation needs consented bank statements and confirmed allocation outcomes.
