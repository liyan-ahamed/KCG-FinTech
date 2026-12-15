# CashBridge ML

CashBridge recommends how incoming bank payments may relate to open invoices. This repository contains a reproducible synthetic ledger, candidate generation, conventional rules, a trained CPU XGBoost classifier, bounded multi-invoice allocation proposals, document extraction, duplicate screening, three-way verification and a FastAPI integration adapter. All recommendations require the host backend's financial controls before posting.

## How the pieces fit together

The candidate pipeline retrieves plausible invoices within the receiving business and computes 15 numerical clues for each transaction-invoice pair. Rules accept clear evidence first. XGBoost ranks unresolved pairs using those same clues. The allocation planner proposes how cash may cover one or more invoices and preserves any excess as unallocated. Separate document tools read invoices, flag potential duplicates and compare supplier invoices with purchase orders and delivery receipts. A *feature* is a clue such as an amount ratio or name similarity. A *label* is the confirmed invoice association used during training.

## Project layout

| Directory | Purpose |
| --- | --- |
| `data/` | Local workspace for reconciliation datasets. |
| `data/raw/` | Original synthetic bank and invoice extracts used to reproduce the prototype. |
| `data/processed/` | Derived tables, candidate pairs and features prepared from the originals. |
| `src/` | Source root for installable Python code. |
| `src/cashbridge_ml/` | Reusable ML modules shared by notebooks, tests and the backend. |
| `src/cashbridge_ml/synthetic/` | Seeded ledger simulator and its command-line entry point. |
| `data/raw/synthetic/` | Seed-42 CSV tables and dated operational events. |
| `src/cashbridge_ml/api/` | FastAPI router and Pydantic response schema. The backend can later include the router and manage its own PostgreSQL access. |
| `notebooks/` | Interactive experiments and Matplotlib visualizations. Start with `00_environment.ipynb`. |
| `models/` | Saved XGBoost and Logistic Regression artifacts, schema and selected configuration. |
| `reports/evaluation/` | Measured rule, supervised and final evaluation reports and plots. |
| `tests/` | Pytest checks for accounting, matching, OCR, verification and API behavior. |
| `data/demo/` | Independent seed-2027 ledger and synthetic document samples for the hackathon. |
| `src/cashbridge_ml/documents/` | PDF and OCR extraction plus duplicate screening. |
| `src/cashbridge_ml/verification/` | Purchase-order, receipt and supplier-invoice comparisons. |
| `scripts/` | Reproducible demo, document generation and final evaluation commands. |
| `.venv/` | Local Python environment created during setup. It keeps project dependencies separate from other Python projects. |

The ignore rules exclude the local environment, raw synthetic training extracts, generated candidate pairs and OCR model cache. The separate demo fixtures, trained model artifacts and evaluation reports are available in the workspace.

## Install on an Apple Silicon Mac

Use a native terminal on your M4. Run these commands from the directory containing this README. The project targets Python 3.13. With [Homebrew](https://brew.sh/) installed, obtain Python and the OpenMP runtime used by CPU libraries:

```sh
brew install python@3.13 libomp
python3.13 -c "import platform; print(platform.machine())"
```

Expect `arm64`. If you see `x86_64`, reopen the terminal with Rosetta disabled and select a native Python before creating the environment. XGBoost publishes a macOS Apple Silicon wheel with CPU support. [XGBoost installation guide](https://xgboost.readthedocs.io/en/stable/install.html)

```sh
python3.13 -m venv .venv
source .venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

The requirements file installs the local project in editable mode along with Pytest, the HTTP test client, Uvicorn and notebook tools. Editable mode makes changes under `src/` available the next time Python imports the package. Runtime dependency ranges live in `pyproject.toml`. Install the optional document stack with `python -m pip install '.[documents]'`.

### Using the existing Anaconda OpenMP runtime on this Mac

This workspace already has native Python 3.13 and Anaconda's OpenMP library. The prepared environment uses a link under `.venv/openmp/` to make just that library available to XGBoost. After activation, run the export below in each new shell. If rebuilding the environment on this Mac, also recreate the link first:

```sh
mkdir -p .venv/openmp
ln -sf /opt/anaconda3/lib/libomp.dylib .venv/openmp/libomp.dylib
export DYLD_FALLBACK_LIBRARY_PATH="$VIRTUAL_ENV/openmp${DYLD_FALLBACK_LIBRARY_PATH:+:$DYLD_FALLBACK_LIBRARY_PATH}"
```

The Homebrew installation above supplies the runtime at XGBoost's standard path and can skip these three commands.

## Verify the environment

```sh
python -c "import sys; print(sys.executable)"
python -m pip check
python -m pytest -q
```

Expect the executable path to end in `.venv/bin/python`, pip to report no broken requirements, and all tests to pass. The tests import the scientific libraries, construct the CPU classifier and call the health endpoint in memory.

To try the notebook, run `python -m jupyterlab notebooks/00_environment.ipynb` from the activated environment. Run all cells. Look for the virtual environment's Python path, `arm64 cpu`, and a figure reading “Matplotlib is ready.”

To check the API in a browser, start the development server:

```sh
python -m uvicorn cashbridge_ml.api.app:app
```

Open <http://127.0.0.1:8000/ml/health>. The expected response is `{"status":"ok"}`. This endpoint checks that the API can respond. It requires no model file or database credentials. For later integration, the existing FastAPI application can import `router` from `cashbridge_ml.api.app` and call `app.include_router(router)`.

Stop the server or notebook with Control-C. Run `deactivate` when finished, and use `source .venv/bin/activate` when returning in a new terminal.

## Generate and explore the synthetic ledger

The default extract uses seed 42, INR throughout, invoice dates in the year starting April 1, 2025, and settlement dates that can extend beyond that year. From the project root with the virtual environment active, reproduce the extract in a fresh directory:

```sh
python -m cashbridge_ml.synthetic --seed 42 --output data/raw/replay
python -m cashbridge_ml.synthetic --seed 7 --businesses 3 --customers 45 --invoices 800 --transactions 950 --output data/raw/small
python -m pytest -q tests/test_synthetic.py
python -m jupyterlab notebooks/01_synthetic_ledger.ipynb
```

A fixed seed and sizes reproduce the same rows in the same order with the same Python and dependency versions. Sizes are positive integers with at least one customer per business. Small runs can contain a subset of scenarios. The CLI publishes the five files together into a fresh directory. The notebook reads the default directory and shows samples, missing cells, distributions, narration quality, timing and scenario counts. Change its `folder` variable to explore another run.

| CSV | One row per | Relationship and intended use |
| --- | --- | --- |
| `businesses.csv` | Seller | `business_id` identifies the SME that owns a bank account and issues invoices. Match within that seller. |
| `customers.csv` | Customer account | Each customer belongs to one seller. Join the invoice's customer ID here for the expected payer name. |
| `invoices.csv` | Issued invoice | Contains its owner, customer, issue and due dates, gross amount and **closing** outstanding balance. |
| `bank_transactions.csv` | Imported statement entry | Contains the receiving business, statement date, amount, method, bank reference and raw narration. A new row ID identifies each import entry, including a duplicate copy. |
| `payment_allocations.csv` | Application of cash from one transaction to one invoice | Ground truth. Join using both entity keys as appropriate. Several rows can share a transaction ID (bundle) or invoice ID (instalments). Unrelated receipts and duplicate copies have zero allocation rows. |

**Accounting.** Every amount column ending in `_paise` is an integer. One rupee equals 100 paise. For each invoice, closing outstanding equals the gross amount less the sum of allocated cash, documented TDS and documented credit notes. For each applied receipt, allocated cash sums exactly to the statement amount. The generator records each adjustment on the settlement date with its own synthetic document reference. TDS and credit notes use illustrative fixture percentages. A repeated statement entry shares the original bank reference, amount, date and narration. Count the underlying receipt once when totaling economic cash.

**Prediction-time data.** Use the raw statement, the receiving business, and invoice/customer information available on the transaction date. Compare a candidate invoice reference with the actual narration where present. Keep raw entity keys for joins. Omit closing outstanding from prediction features because it includes later settlements. A historical balance requires only allocations and adjustments already confirmed before the decision. With date-only records, use prior days unless a reliable intraday order is available. Keep allocation amounts, document IDs, scenario tags, quality tags and true invoice links on the evaluation side. Use the Razorpay links marked `razorpay_metadata` as known gateway associations in a separate workflow. The generic bank narration does not carry those links. Keep duplicate copies and instalments together when building evaluation splits to prevent overlap.

**Examples from seed 42**

- Business B0001 receives ₹23,600 with the narration “INWARD CREDIT.” Two customers have invoices for exactly that amount on the payment date. The simulator knows the payer, but the statement alone cannot distinguish them. A matcher should be able to request review.
- Business B0002 receives ₹310,066.75. The payer is abbreviated as “Sahyadri C P L.” The allocation splits ₹25,513.75 to INV-0009202 and ₹284,553.00 to INV-0000622. Comparing the payment to individual invoice totals would miss both.
- Invoice INV-0004512 closes with ₹5,321.40 in cash and ₹108.60 in documented TDS. Treating the ₹108.60 difference as an unpaid balance would misstate the receivable.

## Candidate generation and numerical features

The generated pair table is `data/processed/reconciliation/candidate_pairs.csv.gz`. Each row is one proposed invoice for one statement entry. A positive label means the transaction actually allocated cash to that invoice. The same transaction ID can have multiple positive rows. Keep this key for allocation evaluation. For downstream inputs select `FEATURE_COLUMNS` from `cashbridge_ml.reconciliation.features`. The three IDs and the label are metadata.

### Reproduce or inspect the export

The existing synthetic extract already has its operational feed. For a newly generated five-file extract, first run the ledger replay once with the same seed and source directory. This verifies the replay against the original bank and master records before writing `operational_events.csv`. Then build candidates in a fresh output directory:

```sh
# Only for a fresh synthetic extract lacking operational_events.csv:
python -m cashbridge_ml.synthetic.ledger --source data/raw/replay --seed 42
python -m cashbridge_ml.reconciliation --source data/raw/replay --output data/processed/replay
python -m pytest -q tests/test_reconciliation.py
python -m jupyterlab notebooks/02_candidate_features.ipynb
```

The notebook opens the default seed-42 paths. It explains the 15 numerical features, displays source records beside positive and negative feature vectors, and plots distributions by label.

### What the matcher knows on a given day

The simulator emits a separate operational event at receipt verification and a dated notice for each documented adjustment. These are simulated accounting records. Their publication schedule is an explicit assumption of this dataset. Cash and any applied adjustment reduce the running balance once, at posting. An earlier notice makes the expected net payment searchable while the invoice is still open. The initial balance is the issued amount. The closing balance column never enters retrieval or feature calculation.

An invoice is eligible starting on its issue date. A ledger event recorded on Monday is first visible on Tuesday. Thus Monday's payments cannot supply history for another Monday transaction. History is scoped to the candidate's business and customer. The customer master is assumed static in this simulation. A live adapter needs names and payer identifiers valid at the decision time, original invoice references as printed, and verified ledger events with their actual recording dates. A statement transaction reference identifies a receipt and cannot stand in for a payer identifier.

### How candidates are retrieved

Each business has separate sorted indexes of open balances, expected payments after documented adjustments, invoice references and due dates. Closed invoices leave the indexes. A request retrieves every exact amount and exact reference hit, near neighbors by amount and reference, and due-date neighbors. It also retrieves due-date neighbors among the three strongest plausible customer names and among customers with a matching bank-provided identifier. Name comparison uses distinct customer records within the business. Invoice feature extraction runs only on the union of the retrieved IDs. Amount is one route into the candidate set, so partial and bundled payments can also enter through name, reference or date.

The reference parser understands the synthetic INV-plus-digits format, including spaces, separators and multiple references. For a live register whose database ID differs from the printed reference, provide the separate `invoice_reference` column and adapt the parser to that seller's reference conventions. Payer identifiers are optional opaque strings. Preserve leading zeros. Without both identifiers the feature is missing. Missing descriptions, references, due dates, payment amounts and absent adjustment evidence likewise produce missing values for the affected comparisons. Business, request ID and transaction date are required.

### Use the same code in a live adapter

```python
from cashbridge_ml.reconciliation.candidates import CandidatePipeline
from cashbridge_ml.reconciliation.features import FEATURE_COLUMNS

# DataFrames from the tenant-scoped register and verified bookkeeping feed.
pipeline = CandidatePipeline(invoices, customers, operational_events)
rows, eligible_count = pipeline.for_transaction(bank_record)
feature_vectors = [[row[field] for field in FEATURE_COLUMNS] for row in rows]
```

The instance advances chronologically within each business. Initialize it from a consistent snapshot and refresh it when the upstream register changes. For an older request, start a fresh replay. The batch command calls this same method. After retrieval finishes, it reads allocation keys to attach labels and evaluate recall. Every imported credit is included, including duplicate entries and Razorpay receipts. Known gateway invoice associations are withheld in this retrieval benchmark.

### Seed-42 retrieval results

Across 12,000 statement entries, 2,843,636 same-business open invoice comparisons were possible. The pipeline constructed 365,400 pairs, averaging 30.45 per entry. It retained 11,193 of 11,199 true associations, including every component of 819 of 823 bundles. Six links fell outside the retrieval windows: four bundle components, one instalment and one partial payment. Candidate generation sets an upper bound on later model recall. The table includes 179 incorrect pairs with identical amounts and 90,157 incorrect pairs with name similarity of at least 0.85.

The companion `retrieval_evaluation.csv` has one row per statement entry, including requests with zero candidates. Compare retrieved true count with total true invoice count there. Computing recall from the labelled pairs alone would hide misses. The original allocations retain the amounts needed for later allocation evaluation.

## Rule baselines

Run `python -m cashbridge_ml.reconciliation.evaluate_rules` from the project root. It reads the current candidate pairs and writes `reports/evaluation/rule_baselines/metrics.json` plus one decision CSV for each baseline. Use `--source`, `--processed` and `--output` to select other extracts. The decision files contain status, selected invoice when applicable, ranked invoice IDs, and a reason. Import `decide` from `cashbridge_ml.reconciliation.rules` to apply the same deterministic rules to a live candidate list.

The amount baseline chooses a unique exact balance match and asks for review when several candidates have that amount. The stronger baseline ranks eligible invoices by exact reference, known payer ID, exact amount, documented adjustment, customer name and due date. It recognizes a partial payment when the cash is below the current balance. A unique strong reference or payer ID with corroboration, or an exact amount with a nearly exact name, can produce an exact match. A plausible leader with weaker evidence is a suggestion for review. Close scores and conflicting references remain ambiguous. A future-dated invoice is ineligible.

The evaluator excludes Razorpay entries whose invoice association is already supplied by gateway metadata. It detects repeated bank rows using business, bank reference, amount, date and narration. Only the first copy is processed. For evaluation, the copies share the original receipt's invoice truth because their statement IDs are arbitrary. A live system should persist the receipt fingerprint so a later import cannot book it twice.

Metrics use external, nonduplicate transactions. Top-1 accuracy means the first ranked invoice is correct among transactions that have a true invoice. Precision, recall and F1 count **automatic exact matches**. A suggested match remains a manual-review item. False matching rate is wrong automatic decisions divided by evaluated transactions. Manual review rate counts suggestions and ambiguous results. Retrieval recall counts true invoice links present in the candidate set. Processing time measures rule decisions over precomputed candidates and excludes CSV loading and candidate generation.

The straightforward segment contains single-invoice full payments and documented TDS or credit-note cases. The ambiguous segment contains bundles, partial payments, instalments, opaque receipts and unrelated credits. On the seed-42 extract the stronger rules reach 88.7% top-1 accuracy and 72.7% automatic recall with 100% measured automatic precision. Suggestions and ambiguous cases send 32.0% of external transactions to review. The amount baseline reaches 50.8% top-1 accuracy and 50.7% automatic recall. These are synthetic-fixture measurements. The stronger rules succeed on clean references, abbreviations and documented net amounts. They struggle with anonymous equal-amount receipts, bundled allocations and weak partial payments. The ranked list is an invoice recommendation, not an allocation of a bundle's total cash.

## Supervised candidate classification

Run `python -m cashbridge_ml.train` after generating candidate pairs. The script writes fitted XGBoost and Logistic Regression artifacts with the feature schema and configuration under `models/supervised/`. It writes split counts, test scores, metrics and plots under `reports/evaluation/supervised/`. Open `notebooks/03_supervised_training.ipynb` to inspect them. The model sees only the 15 numerical features listed in `FEATURE_COLUMNS`. IDs and labels stay outside the feature matrix.

Transactions are assigned by date to train, validation and test periods, and every invoice candidate for one transaction follows it. Business B0010 forms a separate business holdout. The operational history features use prior-day verified records, including earlier records from the held-out business that would have been known at prediction time. The split intentionally measures generalisation to that business's customer names and patterns. It does not measure cold-start performance with no previous operational records.

Logistic Regression uses median imputation, missingness indicators, scaling and balanced class weights. XGBoost uses native missing-value handling, positive-class weighting and CPU histogram trees. A three-configuration search chooses XGBoost settings by validation PR-AUC. Validation data also selects a score cutoff for automatic recommendations by transaction F1. A lower cutoff produces review suggestions. Automatic decisions additionally need a score lead of 0.15 over the next candidate. These scores are uncalibrated and must not be described as probabilities.

The metrics file reports candidate precision, recall, F1, PR-AUC and confusion matrix, plus transaction top-1 accuracy, top-3 recall, automatic-match precision, recall and F1, false matching rate, manual review rate and retrieval recall. It breaks out ambiguous receipts and the unseen business. The comparison plot uses the same chronological test requests for the two rule baselines, Logistic Regression and XGBoost. Synthetic-data measurements cannot establish real-world accuracy. The next production validation would need real bank narrations, temporal master data and independently confirmed allocations.

## Hybrid reconciliation service

`cashbridge_ml.reconciliation.hybrid.HybridEngine` accepts invoice, customer and verified operational-event DataFrames, a saved model directory and a SQLite confirmation-log path. Pass each imported bank record to `recommend` in chronological order within its business. The result is a JSON-compatible dictionary containing the transaction ID, up to three invoice IDs, each candidate's score and score type, readable factors, a proposed allocation in integer paise, status and a confirmation flag. Rule scores and XGBoost scores use different scales. XGBoost scores are ranking signals and are not calibrated probabilities.

The service validates required identifiers, date and positive whole-paise amount. It persists imported transaction IDs and bank references in SQLite to detect repeats across engine restarts, and checks the confirmation log for already reconciled transactions. A Razorpay record with known gateway invoice IDs is reported as previously reconciled. The rule layer handles reliable exact matches. Remaining candidates use the saved XGBoost model and validation-selected thresholds. A clear score lead of 0.15 is needed for a suggestion. Close or weak scores become ambiguous or unmatched. Every proposed match, including a deterministic exact match, requires accountant confirmation before booking.

`confirm` accepts an accountant ID and one or more explicit invoice allocations. It atomically records the decision in SQLite, verifies business ownership and current open balance, prevents duplicate invoice lines and duplicate transaction confirmation, and rejects total cash above the transaction amount. A manual correction can choose an eligible invoice outside the top three. The confirmation log is an audit and future retraining source. It does not modify the accounting ledger. The backend must post the approved allocation to its financial records and refresh the invoice and event snapshot. If the input has an outstanding-balance snapshot and no event feed, the engine uses that snapshot as the starting balance. If events are provided, it replays them from issued amounts by date.

Run `python scripts/demo_hybrid.py` to print three synthetic recommendations as JSON. The demo uses a temporary confirmation log. Production should implement this confirmation boundary against the existing PostgreSQL backend, using transactions and uniqueness constraints.

## Phases 7–11: allocation, documents and integration

The bounded `AllocationPlanner` in `src/cashbridge_ml/reconciliation/allocation.py` searches up to 15 ranked invoices and combinations of at most three within one customer account. It proposes exact cash combinations, partial payments, documented TDS or credit-note net amounts, alternatives, and unallocated excess. All amounts are integer paise. Accountant confirmation is required. The ML model ranks invoice candidates and does not post cash.

`src/cashbridge_ml/documents/` extracts embedded text from PDFs with pypdf and recognizes scans with pretrained PaddleOCR. Field parsing produces validated JSON, nullable unreadable fields and review issues. The duplicate screen combines SHA-256, normalized invoice numbers, identifiers, amounts, dates, RapidFuzz and TF-IDF. `src/cashbridge_ml/verification/three_way.py` compares purchase orders, receipts and supplier invoices with configurable quantity and price tolerances.

`src/cashbridge_ml/api/integration.py` provides the `/api/v1/ml` router and OpenAPI schema. The standalone app exposes health and schema routes. The main backend must inject authenticated business context and a tenant-scoped data provider before business routes work. See `API_DOCUMENTATION.md` and `BACKEND_INTEGRATION.md`. No independent authentication or financial posting service was added.

### Install and run locally

From the repository root on native macOS arm64 with Python 3.13:

```sh
python3.13 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m pip install '.[documents]'
python -m pip check
python -m pytest -q
python scripts/hackathon_demo.py --core
python scripts/hackathon_demo.py
python -m uvicorn cashbridge_ml.api.integration:app
```

The first scanned-document run downloads pretrained PaddleOCR weights into `.cache/paddlex/`. If XGBoost cannot find OpenMP on this Mac, use the `DYLD_FALLBACK_LIBRARY_PATH` setup earlier in this README. The API's OpenAPI document is at `http://127.0.0.1:8000/openapi.json`; health is at `/api/v1/ml/health`. Backend-provided authentication and tenant data are required for reconciliation routes.

To regenerate the isolated demo from its scripts after moving the current `data/demo/ledger/` and `data/demo/documents/` directories, run:

```sh
python scripts/generate_demo_documents.py
python scripts/generate_hackathon_demo.py
```

`python scripts/evaluate_final.py` refreshes the final reports using the existing seed-42 model and data. It runs real pretrained OCR on three scan formats. See `MODEL_CARD.md`, `EVALUATION_REPORT.md`, `HACKATHON_DEMO.md`, `LIMITATIONS.md` and `JURY_QA.md` for results and demonstration guidance. The optional OCR stack is CPU compatible with Python 3.13 on Apple Silicon, as reflected by the [PaddlePaddle wheel](https://pypi.org/project/paddlepaddle/3.3.1/) and [PaddleOCR installation guide](https://www.paddleocr.ai/latest/en/version3.x/installation.html).

On a fresh checkout where ignored seed-42 raw and candidate CSVs have not yet been generated, run these commands before refreshing the final evaluation. They reproduce the original data and candidate inputs without fitting a new model:

```sh
python -m cashbridge_ml.synthetic --seed 42 --output data/raw/synthetic
python -m cashbridge_ml.synthetic.ledger --source data/raw/synthetic --seed 42
python -m cashbridge_ml.reconciliation --source data/raw/synthetic --output data/processed/reconciliation
python -m cashbridge_ml.reconciliation.evaluate_rules
python scripts/evaluate_final.py
```

Each generator expects a new output directory so it cannot silently overwrite an existing extract. The shipped model and reports are already present; regeneration is needed only when those ignored input CSVs are absent.
