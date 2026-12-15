# CashBridge ML API contracts

Mount `cashbridge_ml.api.integration.router` in the authenticated FastAPI backend. The backend must override `authenticated_context` with a dependency that derives the current business from its verified JWT and RBAC rules. It must override `reconciliation_engine` with an adapter built from tenant-scoped invoice, customer and verified-event records. The ML router rejects a transaction or document whose `business_id` differs from that context. The standalone app answers health and OpenAPI requests; business routes return 503 until those providers are configured.

| Route | Input | Output |
| --- | --- | --- |
| `GET /api/v1/ml/health` | none | status |
| `POST /api/v1/ml/reconcile` | `BankTransaction` | top-three recommendation |
| `POST /api/v1/ml/reconcile/batch` | up to 50 transactions | ordered recommendation list |
| `POST /api/v1/ml/allocate` | `BankTransaction` | proposed cash allocations and alternatives |
| `POST /api/v1/ml/documents/extract` | media type, type and base64 document, up to 10 MiB | extracted fields and review issues |
| `POST /api/v1/ml/documents/duplicates` | new and up to 100 existing document metadata records | scoped duplicate suggestions |
| `POST /api/v1/ml/documents/verify` | purchase order, receipt and invoice lines | discrepancy report |
| `GET /api/v1/ml/model/info` | none | model version and feature schema |
| `GET /api/v1/ml/model/metrics` | none | measured synthetic evaluation |

The extraction route checks both declared MIME type and file signature. Supported types are PDF, PNG and JPEG. Embedded PDF text is extracted directly. Image and scanned PDF processing requires the PaddleOCR optional environment and pretrained weights. Responses never approve a document or post an allocation. Requests should be sent over TLS by the host backend. The OpenAPI schema is available at `/openapi.json` on the standalone app.
