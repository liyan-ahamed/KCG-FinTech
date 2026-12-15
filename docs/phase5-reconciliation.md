# Phase 5: Universal Payment Reconciliation and ML Integration

Base URL `/api/v1`. Money is integer INR paise. Error codes follow Phase 4: 400 validation, 403 role, 404 not found or other organization, 409 state conflict or duplicate, 413 too large. Staff routes live under `/organizations/{org_id}`. Roles: READ = any member; WRITE = owner/admin/accountant/staff; FINANCE = owner/admin/accountant; MANAGE = owner/admin.

## Core rules

- **Only verified money changes balances.** Balance = total + approved adjustments − active allocations. A balance changes only when an allocation is made through the locked `allocate_payment` service, which happens only after a bank credit is confirmed by an accountant, cash is approved, or a cheque clears.
- **One movement is booked once.** A normalized reference (UTR, cheque, cash voucher) may back only one live payment per organization, across every method and source. This is the partial unique index `uq_payments_live_reference`, plus a pre-check. One bank credit backs at most one payment (`uq_payments_bank_transaction`).
- **Reversals keep history.** Allocations become `reversed` and the payment `cancelled`. Bank rows reopen and cash gets a compensating ledger entry.
- **Organization isolation.** Every table uses composite `(organization_id, id)` foreign keys, and recommendations only ever see that organization's invoices.
- **No automatic financial writes by ML/OCR.** Models only rank. Extractions stay separate until a person verifies them, and three-way checks only hold or release.

## 1. Bank statement import

`POST /bank-statements` (FINANCE, multipart `file`, optional `account_identifier`, optional `column_mapping` JSON). Columns are detected automatically from common Indian bank headers (Date, Narration, Chq./Ref.No., Withdrawal/Deposit, Balance), or set by a mapping such as `{"date":"Txn Date","description":"Narration","reference":"Ref","credit":"Deposit","debit":"Withdrawal","balance":"Balance","date_formats":["%d/%m/%Y"]}`. Bank preamble lines are skipped, and the delimiter is sniffed.

- Amounts accept `1,23,456.78`, `CR/DR`, `(..)` and `₹`/`INR`, with at most 2 decimals.
- A row is rejected, with its row number and a reason in `errors`, if it has both a credit and a debit, no amount, a bad date or amount, or **more fields than the header** (an unquoted comma that would shift amounts).
- Running-balance breaks are reported as warnings.
- Idempotency: the same file (sha256) returns the existing import with `duplicate_file: true`. Each row has an account-scoped fingerprint (org, account, date, amount, reference or narration, and balance or occurrence index), inserted with `ON CONFLICT DO NOTHING`. Re-imports and overlapping statements therefore count rows under `duplicate_count`.
- Classification:
  - `gateway_settlement` (RAZORPAY/RZP): never matched to invoices as customer money. Link it with `POST /bank-transactions/{id}/gateway-settlement {payment_ids}`, which marks the Razorpay payments settled.
  - `cash_deposit`: an internal transfer.
  - `debit`: ignored.
  - `customer_receipt` and `other`: queued as `unmatched`.
- Rows stay for manual review until someone acts on them.
- Lists: `GET /bank-statements`, `GET /bank-statements/{id}`, `GET /bank-transactions?status=&classification=&import_id=&needs_review=`.

## 2. Matching: rules first, XGBoost when provided

`POST /bank-transactions/{id}/recommendations` (WRITE) and `POST /reconciliation/recommend-open` (batch).

- **Rule engine `rule-based-v1`**: reference/UTR found in the invoice number (.30), invoice text similarity (.10), customer name similarity (.20), amount against the outstanding balance (.25), date proximity (.05), and payment history (.10). An identity signal is required, so an amount alone never matches. It proposes full, partial and over-payment allocations, plus exact-sum combinations of 2–3 invoices for one customer. When the top two scores are within 0.10 it sets `ambiguous`. Scores are `heuristic_rank` and not probabilities.
- **Teammate ML**: `RECONCILIATION_MODEL_ENTRYPOINT=pkg.module:build_matcher` (and `RECONCILIATION_MODEL_PATH`) is called through the `app/integrations/matching.py` schema v1.1 with a 10 s timeout.
  - Its output is validated: only offered invoice ids, one customer, and allocations within the payment and the outstanding balances.
  - Any failure (`not_configured`, `import_failed: …`, `load_failed: …`, `timeout`, `invalid_model_output: …`, `model_error: …`) falls back to the rule engine. The reason is stored in `fallback_reason` and shown in the response.
  - `scores_calibrated` is true only when the model claims calibration **and** `RECONCILIATION_MODEL_CALIBRATED=true`.
- Every recommendation is stored with its engine, model version, features, ranked candidates and fallback reason. A new recommendation supersedes the previous one. `GET /reconciliation/engine-status` shows what is active.

## 3. Confirming and correcting (multi-invoice)

`POST /bank-transactions/{id}/confirm` (FINANCE) takes `{allocations:[{invoice_id, amount_paise}], customer_id?, recommendation_id?, acknowledge_ambiguity?, reason?}`.

- It creates one confirmed payment for the bank credit and allocates in stable order.
- The total may be less than the credit. The remainder stays `partially_matched` and can be allocated later, so several payments can pay one invoice.
- Exceeding the credit or any invoice balance is refused. Ambiguous recommendations need `acknowledge_ambiguity: true`.
- The decision is stored as `confirmed` (same invoices as the top suggestion) or `corrected`, with features and model version, as labelled training feedback. `GET /reconciliation/feedback` (FINANCE) exports these labels.
- Other actions:
  - `reject-recommendation`
  - `no-match` (with a reason)
  - `reopen`
  - `reverse` (MANAGE): cancels the payment, reopens the row and returns linked submissions to pending.
  - `reclassify`
- `GET /reconciliation/summary` gives counts by status.

## 4. Customer-reported external payments

- Portal (`X-Portal-Token`): `POST /portal/invoices/{invoice_id}/external-payments` (multipart: `method` upi/gpay/phonepe/paytm/neft/rtgs/imps/bank_transfer, `amount_paise`, `paid_on`, `reference`, optional `receipt` PDF/PNG/JPEG). Also `GET /portal/external-payments` and `POST /portal/external-payments/{id}/withdraw`.
- A submission is **pending only** and never changes a balance. It needs a reference of at least 6 characters, no future date, and a reference not already used.
- Staff: `GET /payment-submissions`, `POST /payment-submissions` (a staff-recorded claim), and `GET /payment-submissions/{id}`, which includes ranked candidate bank credits. Also `GET …/evidence`, `POST …/verify {bank_transaction_id, allocations?, acknowledge_differences?}` (FINANCE) and `POST …/reject`.
- Verification confirms the **bank credit**, not the screenshot, and links the submission to it. Differences in amount, reference or date must be acknowledged.

## 5. Cash and cheques

- **Cash**: `POST /cash-payments` (WRITE) with a customer, amount, receiving employee, `voucher_number` and optional allocations. It starts `pending` with no balance effect.
  - `POST /cash-payments/{id}/approve` (FINANCE) must come from someone other than the recorder and the receiver. It adds a `+` cash ledger entry, allocates and issues a digital receipt.
  - Also `reject`, and `reverse` (MANAGE), which writes a compensating entry and is refused if cash on hand would go negative.
  - Cash never counts as bank cash (`counts_as_physical_cash`).
- **Deposits**: `POST /cash-deposits` writes a `−` ledger entry and cannot exceed cash on hand. `POST /cash-deposits/{id}/match {bank_transaction_id}` marks the bank credit as an internal transfer and creates **no payment and no income**. Also `reverse`.
- `GET /cash/position` returns cash on hand and deposits in transit. `GET /cash/ledger` returns the ledger.
- **Cheques**: `POST /cheque-payments` stays `pending` until clearance. `POST /cheque-payments/{id}/clear {bank_transaction_id}` (FINANCE) needs an unused bank credit of the same amount; it then confirms, allocates and issues a receipt. `POST …/bounce` cancels the cheque.
- Ledger `source_type` values: `cash_payment`/`cash_payment_reversal` (source_id = payment) and `cash_deposit`/`cash_deposit_reversal` (source_id = cash deposit).

## 6. Documents, OCR and extraction

- `POST /financial-documents` (multipart `document_type` = invoice, purchase_order, delivery_receipt, credit_note or payment_receipt) accepts PDF/PNG/JPEG. Magic bytes are checked and the size limit is `MAX_UPLOAD_BYTES`. Files are stored in PostgreSQL (`document_blobs`) so every replica can read them. Download with `GET /financial-documents/{id}/content`.
- Extraction runs the teammate OCR (`DOCUMENT_EXTRACTOR_ENTRYPOINT`). Without it the status is `ocr_unavailable` and the response says to enter the data manually.
- Endpoints: `GET /document-extractions`, `GET /document-extractions/{id}`, `POST …/process`, `POST …/verify {data}` (FINANCE, strict schema per type), `POST …/apply` and `POST …/reject`.
- Applying verified data creates exactly one record:
  - invoice → a **draft** invoice
  - purchase_order → a PO
  - delivery_receipt → a goods receipt
  - credit_note → a **proposed** credit adjustment, approved through `POST /financial-adjustments/{id}/approve` (MANAGE) or `/reject`
  - payment_receipt → a **pending** payment submission

## 7. Duplicate invoice warnings

`GET /invoices/{id}/duplicate-check` and `POST /invoices/duplicate-check` (for a draft). These use the teammate detector (`DUPLICATE_DETECTOR_ENTRYPOINT`, TF-IDF/cosine/RapidFuzz) or the labelled `duplicate-baseline-v1`, which compares number, counterparty, amount, date and line text. The response includes the engine, version and fallback reason. Results are warnings only: nothing is deleted or merged.

## 8. Three-way verification

- `POST /purchase-orders` (lines with `product_code`, quantity, unit price and tax rate), `GET /purchase-orders`, and `POST /purchase-orders/{id}/goods-receipts` (partial deliveries accumulate).
- `POST /invoices/{id}/three-way-check {purchase_order_id}` (FINANCE) works on payable invoices of the same supplier. It compares product ids, quantities against received and ordered (counting earlier invoices against the same PO), unit prices (`THREE_WAY_PRICE_TOLERANCE_BPS`), tax rates and totals.
  - Blocking discrepancies set `payment_hold`. Partial delivery is informational.
  - `POST /three-way-matches/{id}/resolve` (MANAGE, with a note) lifts the hold.
  - `GET /invoices/{id}/payment-readiness` reports whether the invoice is ready.
- Nothing here approves or pays anything.

## Teammate integration contract (status)

| Component | Setting | Status in this repository |
|---|---|---|
| XGBoost matcher | `RECONCILIATION_MODEL_ENTRYPOINT` = `module:factory(model_path)` returning an object with `recommend(MatchInput) -> MatchResult` (and `model_version`, optional `scores_calibrated`) | Interface prepared and validated; exercised only with test doubles. Live engine: `rule-based-v1`. |
| Duplicate detector | `DUPLICATE_DETECTOR_ENTRYPOINT` = `module:factory()` returning `detect(target, others) -> [{invoice_id, score, factors}]` and `version` | Prepared; live engine: `duplicate-baseline-v1`. |
| OCR / extraction | `DOCUMENT_EXTRACTOR_ENTRYPOINT` = `module:factory()` returning `extract(content, content_type, document_type) -> {fields, …}` and `name`, `version` | Prepared; live path: manual entry (`ocr_unavailable`). |
| RapidFuzz | installed package | Optional; `difflib` fallback is used when absent. |
