# CashBridge development progress

## Baseline before Phases 7–11

- Inspected source, tests, synthetic datasets, saved models, notebooks and evaluation reports.
- Existing test suite passed: 26 tests.
- Preserving seed-42 data, fitted models and existing evaluation reports.


## Phase 7 completed

- Added bounded allocation proposals, documented adjustment handling, partial and overpayment handling, alternatives and unallocated cash.
- Added four allocation tests. Full suite passed with 30 tests after Phase 7.

## Phase 8 completed

- Verified PaddlePaddle 3.3.1 macOS arm64 Python 3.13 wheel and installed PaddleOCR 3.8.0 into the existing environment.
- Cached pretrained PP-OCRv6 CPU recognition and detection models. Actual PNG, JPEG and scanned PDF extraction succeeded for the synthetic invoice.
- Added embedded PDF extraction, field parsing, validation, duplicate screening and nine synthetic document files.
- Three document tests passed. Recognition weights live in ignored `.cache/` and are downloaded on first use in a fresh environment.

## Phase 9 completed

- Added SKU/description matching, quantity, prior invoice, price, tax and subtotal checks with financial impact and accountant review.
- Three verification tests passed.

## Phase 10 implementation

- Added tenant-context FastAPI adapter, bounded batch and document routes, Dockerfile, CI workflow and integration contracts.
- Two API integration tests passed.

## Phase 10 completed

- Added model-warmed FastAPI adapter with nine routes, request validation, tenant dependency hooks, upload limits and OpenAPI schema.
- Added Docker image and GitHub Actions workflow. The standalone API needs backend auth and tenant data providers before business routes serve requests.

## Phase 11 evaluation

- Created separate seed-2027 demo ledger and nine synthetic PDF/image documents.
- Measured hybrid reconciliation on the existing chronological test and unseen-business holdout without retraining.
- Measured allocation on nine demo bank rows and actual pretrained OCR on PDF, PNG and JPEG scans. Small sample sizes are documented in the evaluation report.

## Phase 11 completed

- Added same-test comparison for amount rules, multi-feature rules, Logistic Regression, XGBoost and the hybrid. Corrected duplicate-import evaluation to use the underlying bank reference consistently. Selected model and thresholds were not changed.
- Added allocation, document and three-way fixture evaluations, case-level CSVs, metric JSON and comparison charts.
- Added seed-2027 demo ledger, nine sample documents, short and full executable walkthroughs, model card, evaluation report, limits and jury notes.
- Final full suite: 40 passed, one non-failing PaddlePaddle `ccache` warning. `pip check` reported no broken requirements. Full demo completed with actual pretrained OCR.
- Docker image and GitHub Actions workflow were written but not executed in this workspace because Docker and CI runners are unavailable here.
- Production integration still requires the host backend's JWT/RBAC context, PostgreSQL posting transaction, real data validation and worker timeouts. Synthetic fixture scores do not establish real-world accuracy.
