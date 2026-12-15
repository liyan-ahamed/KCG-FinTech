# Questions a jury may ask

**Why rules and XGBoost?** A clear reference or verified payer ID can be handled deterministically. XGBoost ranks candidates when narration, amounts and names are imperfect. Accountant confirmation remains the financial control.

**How is leakage prevented?** Splits keep all candidates for a bank transaction together and hold out later dates. Features use dated operational events, exclude closing balances and raw customer IDs, and are calculated before allocation labels are joined.

**What happens to one payment covering two invoices?** The allocation planner searches bounded combinations within a customer and returns cash amounts per invoice. It keeps alternative exact combinations for review.

**What happens if no invoice fits?** The payment remains unallocated. The service does not invent TDS or force an invoice match.

**How do you avoid double posting?** The prototype stores unique transaction and bank-reference fingerprints and confirms allocations transactionally. The host backend must enforce the same constraints while posting to PostgreSQL.

**Can the score be read as a probability?** No. It is an uncalibrated ranking score. The decision cutoffs came from validation data.

**How accurate is it on real businesses?** This repo has no real-world benchmark. The reported results measure synthetic fixtures and demonstrate the workflow only.

**Why use OCR?** Embedded PDF text is extracted directly. Pretrained PaddleOCR handles scanned documents, then deterministic parsing and checks produce reviewable fields. Unreadable values are left blank.

**Does this replace accounts payable approval?** No. Three-way discrepancies and duplicate warnings are presented to accountants. The backend owns approval and payment posting.
