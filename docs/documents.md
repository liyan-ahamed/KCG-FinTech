# Financial documents

Uploaded documents are stored **inside PostgreSQL** (`financial_documents.content`, `BYTEA` via SQLAlchemy `LargeBinary`). Nothing is kept on the API server's filesystem, so any number of API instances can serve any document. Works on local PostgreSQL and Supabase PostgreSQL (plain `BYTEA`, no extensions). Revision `badfcf9f3da8`.

## What is stored

| Column | Meaning |
|---|---|
| `content` | File bytes (`BYTEA`, deferred: never loaded by list or metadata queries; `STORAGE EXTERNAL`, since images and PDFs are already compressed) |
| `filename` | Original name, sanitized (path stripped, unsafe characters replaced) |
| `content_type` | MIME type **detected from the bytes**, not the client's claim |
| `size_bytes`, `sha256` | Size and SHA-256 of `content`; a database check requires `octet_length(content) = size_bytes ≤ 5 MB` |
| `organization_id`, `uploaded_by`, `created_at` | Tenant, uploading user (null for portal customers), upload time (`uploaded_at` in responses) |
| `source` | `staff` or `customer` |
| `document_type` | `invoice`, `payment_proof`, `purchase_order`, `delivery_receipt`, `dispute_evidence`, `other` |
| `invoice_id`, `payment_id`, `dispute_id` | Links, each with a composite foreign key `(organization_id, id)` so a document cannot point into another organization |
| `storage_key` | Legacy only: documents written to local disk before this revision. Null for new rows |

Purchase orders and delivery receipts have no tables of their own; they are documents of that type linked to an invoice (and to a dispute when uploaded there).

Link rules: `invoice`, `purchase_order` and `delivery_receipt` need `invoice_id`; `payment_proof` needs `payment_id` or `invoice_id`; `dispute_evidence` is uploaded through the dispute routes, which also add a message to the dispute thread. Every linked record must belong to the organization (404 otherwise).

## Validation

- Accepted: PNG (`.png`), JPEG (`.jpg`, `.jpeg`), WebP (`.webp`), PDF (`.pdf`). Maximum **5 MB** per file (`MAX_UPLOAD_BYTES`, capped at 5 MB).
- The format is detected from the file signature. The extension must match the detected format, and a specific declared `Content-Type` must agree (generic `application/octet-stream` is fine).
- Images are fully decoded with Pillow (corrupt or truncated images are rejected). Images over 40 megapixels are rejected (decompression-bomb protection). PDFs must have a valid `%PDF-x.y` header and a trailing `%%EOF`.
- Oversized requests are refused from `Content-Length` before the body is read; the body read itself is bounded too.

| Status | Meaning |
|---|---|
| 413 | Larger than 5 MB |
| 415 | Unsupported format, or extension or declared type contradicts the content |
| 422 | Empty, corrupt, truncated or oversized-dimension file; wrong form field values |
| 409 | Bytes not in the database yet (legacy file) or checksum mismatch on read |

## Endpoints (all under `/api/v1`)

Staff routes need `Authorization: Bearer <access token>`; membership of `{org_id}` is checked in the database and non-members get 404. Upload: Write roles (owner, admin, accountant, staff). Read, view and download: Read roles (including the read-only `auditor`).

| Method and path | Request | Response |
|---|---|---|
| `POST /organizations/{org_id}/documents` | multipart: `file`, `document_type?` (default `other`), `invoice_id?`, `payment_id?` | 201 document metadata |
| `POST /organizations/{org_id}/invoices/{invoice_id}/documents` | multipart: `file`, `document_type?` (default `invoice`), `payment_id?` | 201 document metadata (planned-contract route) |
| `GET /organizations/{org_id}/documents` | filters `invoice_id`, `payment_id`, `dispute_id`, `document_type[]`, `source`; `cursor`, `limit` | `{items:[metadata],next_cursor}` |
| `GET /organizations/{org_id}/documents/{id}` | | metadata |
| `GET /organizations/{org_id}/documents/{id}/content` | | file bytes, `Content-Disposition: inline` |
| `GET /organizations/{org_id}/documents/{id}/download` | | file bytes, `Content-Disposition: attachment` (audited) |
| `POST /organizations/{org_id}/disputes/{id}/documents` | multipart: `file`, `note?`, `document_request_id?`, `document_type?` (default `dispute_evidence`) | `{document, message}` |

Staff metadata: `{id, organization_id, invoice_id, payment_id, dispute_id, document_type, filename, content_type, size_bytes, sha256, source, uploaded_by, uploaded_at, created_at, content_available}`. **No JSON response ever contains file bytes.**

Customer portal routes use the `X-Portal-Token` header. A customer sees documents on its own disputes (from either side) and documents it uploaded itself; internal staff documents are not visible. Invoice-scoped tokens are limited to that invoice. Everything else returns 404.

| Method and path | Request | Response |
|---|---|---|
| `POST /portal/documents` | multipart: `file`, `invoice_id` (issued invoice in scope), `document_type?` = `purchase_order`, `delivery_receipt`, `payment_proof` or `other` | 201 metadata |
| `GET /portal/documents` | `invoice_id?`, `dispute_id?`, `cursor`, `limit` | `{items,next_cursor}` |
| `GET /portal/documents/{id}` | | metadata (without `organization_id` or `uploaded_by`) |
| `GET /portal/documents/{id}/content`, `/download` | | file bytes (downloads are audited) |
| `POST /portal/disputes/{id}/documents` | multipart: `file`, `note?`, `document_request_id?`, `document_type?` | `{document, message}` |

File responses carry `ETag` (the SHA-256; `If-None-Match` returns 304), `Cache-Control: private, no-store`, `X-Content-Type-Options: nosniff` and `Content-Security-Policy: default-src 'none'; sandbox`. Because downloads need an `Authorization` or `X-Portal-Token` header, the frontend should `fetch` the bytes and show them through an object URL.

## OCR (ML teammate)

`app/integrations/ocr.py` is the contract for PaddleOCR or any other engine: `pending_documents(session, organization_id, document_types=…, uploaded_after=…)` lists metadata, `load_for_ocr(session, organization_id, document_id)` returns `OcrDocument{content: bytes, content_type, sha256, …}` after verifying the checksum, and `OcrEngine.extract(document) -> OcrResult` is the engine protocol. PDFs need page rendering before image OCR. A separate ML service can instead read `GET /organizations/{org_id}/documents/{id}/content` with an `auditor` member's token. The backend does no OCR itself.

## Existing documents

The migration keeps every existing row. Documents attached to disputes through messages or document requests get `dispute_id` and `document_type = dispute_evidence`. Any legacy files still on disk are copied in with `PYTHONPATH=. python scripts/import_legacy_documents.py` (dry run) and `--apply` (imports only files whose SHA-256 matches and that are within 5 MB). Downgrading refuses to run while any document exists only in the database.

## Operations

- Each document adds its size to the database, so plan database size and backups accordingly (Supabase plans have database size quotas).
- With Supabase, keep this table out of the auto-generated Data API, or enable row-level security on it: the backend connects directly and enforces access itself.
