# Financial documents

Document bytes are kept in durable shared storage (`app/integrations/storage.py`, added in Phase 5). The default backend, `DOCUMENT_STORAGE_BACKEND=database`, stores them in PostgreSQL (`document_blobs`), so any number of API instances can serve any document; `filesystem` is for single-node development only. `financial_documents` holds the metadata and the links. Works on local PostgreSQL and Supabase PostgreSQL (no extensions). Links and types: revision `badfcf9f3da8`.

## What is stored

| Column | Meaning |
|---|---|
| `storage_key` | Where the bytes are: `db:{org}/{id}` in `document_blobs` (default), otherwise a path under `DOCUMENT_STORAGE_DIR` |
| `filename` | Original name, sanitized (path stripped, unsafe characters replaced) |
| `content_type` | MIME type; **detected from the bytes** on the document and dispute routes |
| `size_bytes`, `sha256` | Size and SHA-256 of the bytes; the checksum is verified on every view and download |
| `organization_id`, `uploaded_by`, `created_at` | Tenant, uploading user (null for portal customers), upload time (`uploaded_at` in responses) |
| `source` | `staff` or `customer` |
| `document_type` | Required, checked: `invoice`, `purchase_order`, `delivery_receipt`, `credit_note`, `payment_receipt`, `bank_statement`, `dispute_evidence`, `other` (one vocabulary with Phase 5 document intelligence) |
| `invoice_id`, `payment_id`, `dispute_id` | Links, each with a composite foreign key `(organization_id, id)` so a document cannot point into another organization |

Purchase orders and delivery receipts uploaded here are documents of that type linked to an invoice (and to a dispute when uploaded there). Structured purchase orders and goods receipts for three-way matching are Phase 5 records (`/procurement`), and documents for OCR extraction go through `POST /organizations/{org_id}/document-extractions`.

Link rules on the document routes: `invoice`, `purchase_order`, `delivery_receipt` and `credit_note` need `invoice_id`; `payment_receipt` needs `payment_id` or `invoice_id`; `dispute_evidence` is uploaded through the dispute routes, which also add a message to the dispute thread. Every linked record must belong to the organization (404 otherwise).

## Validation

- Accepted: PNG (`.png`), JPEG (`.jpg`, `.jpeg`), WebP (`.webp`), PDF (`.pdf`). Maximum **5 MB** per file (`MAX_UPLOAD_BYTES`, capped at 5 MB).
- These rules apply to the document and dispute upload routes. The format is detected from the file signature. The extension must match the detected format, and a specific declared `Content-Type` must agree (generic `application/octet-stream` is fine).
- Images are fully decoded with Pillow (corrupt or truncated images are rejected). Images over 40 megapixels are rejected (decompression-bomb protection). PDFs must have a valid `%PDF-x.y` header and a trailing `%%EOF`.
- Oversized requests are refused from `Content-Length` before the body is read; the body read itself is bounded too.

| Status | Meaning |
|---|---|
| 413 | Larger than 5 MB |
| 415 | Unsupported format, or extension or declared type contradicts the content |
| 422 | Empty, corrupt, truncated or oversized-dimension file; wrong form field values |
| 409 | Bytes missing from storage, or checksum mismatch on read |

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

Staff metadata: `{id, organization_id, invoice_id, payment_id, dispute_id, document_type, filename, content_type, size_bytes, sha256, source, uploaded_by, uploaded_at, created_at}`. **No JSON response ever contains file bytes.**

Customer portal routes use the `X-Portal-Token` header. A customer sees documents on its own disputes (from either side) and documents it uploaded itself; internal staff documents are not visible. Invoice-scoped tokens are limited to that invoice. Everything else returns 404.

| Method and path | Request | Response |
|---|---|---|
| `POST /portal/documents` | multipart: `file`, `invoice_id` (issued invoice in scope), `document_type?` = `purchase_order`, `delivery_receipt`, `payment_receipt` or `other` | 201 metadata |
| `GET /portal/documents` | `invoice_id?`, `dispute_id?`, `cursor`, `limit` | `{items,next_cursor}` |
| `GET /portal/documents/{id}` | | metadata (without `organization_id` or `uploaded_by`) |
| `GET /portal/documents/{id}/content`, `/download` | | file bytes (downloads are audited) |
| `POST /portal/disputes/{id}/documents` | multipart: `file`, `note?`, `document_request_id?`, `document_type?` | `{document, message}` |

File responses carry `ETag` (the SHA-256; `If-None-Match` returns 304), `Cache-Control: private, no-store`, `X-Content-Type-Options: nosniff` and `Content-Security-Policy: default-src 'none'; sandbox`. Because downloads need an `Authorization` or `X-Portal-Token` header, the frontend should `fetch` the bytes and show them through an object URL.

## OCR (ML teammate)

OCR goes through Phase 5 document intelligence: `app/integrations/ocr.py` loads the teammate's extractor from `DOCUMENT_EXTRACTOR_ENTRYPOINT` (`extract(content, content_type, document_type)`), and `app/services/document_extraction.py` runs it on documents uploaded to `/document-extractions`, with human verification before anything is applied. The backend does no OCR itself. A separate service can read any document's bytes with `GET /organizations/{org_id}/documents/{id}/content` and an `auditor` member's token.

## Existing documents

The migration keeps every existing row. Documents attached to disputes through messages or document requests get `dispute_id` and, if they had no type, `document_type = dispute_evidence`; any other row without a type becomes `other`. Documents still on a node's filesystem (written before durable storage, or with the `filesystem` backend) are copied into database storage with `PYTHONPATH=. python scripts/import_legacy_documents.py` (dry run) and `--apply` (copies only files whose SHA-256 matches, then repoints `storage_key`).

## Operations

- With the database backend, each document adds its size to the database, so plan database size and backups accordingly (Supabase plans have database size quotas).
- With Supabase, keep `financial_documents` and `document_blobs` out of the auto-generated Data API, or enable row-level security on it: the backend connects directly and enforces access itself.
