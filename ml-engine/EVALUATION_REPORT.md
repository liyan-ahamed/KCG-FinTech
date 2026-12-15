# CashBridge measured evaluation

All payment results in this report use the seed-42 synthetic ledger and the same 1,197 chronological test bank entries. The final comparison identifies an economic receipt by business and bank reference, so a duplicate import with a different row ID is scored against the original receipt. Already associated Razorpay records and subsequent duplicate imports are excluded. The test period contains no unrelated incoming credits after those exclusions. That limits what its false matching rate can tell us about unrelated payments. The separate seed-2027 demonstration includes one unrelated credit.

## Metric definitions

- Top-1 accuracy counts transactions whose highest ranked invoice is in their confirmed allocation, divided by the 1,197 test receipts with an allocation.
- Top-3 candidate recall counts receipts with a correct invoice among the first three, divided by those same 1,197 receipts.
- Precision counts correct automatic exact matches divided by all automatic exact matches. Recall counts correct automatic exact matches divided by receipts with a true association. F1 combines these two values.
- False matching rate counts wrong automatic exact matches divided by all 1,197 test receipts. Manual review rate counts suggested and ambiguous results divided by all 1,197. Recommendation coverage counts exact, suggested or ambiguous results divided by all 1,197.
- Candidate retrieval recall counts true allocation links appearing in the retrieved candidate set divided by all true allocation links. The saved standalone XGBoost test report measured 99.84%.
- PR-AUC and the confusion matrix are candidate-pair metrics. The remaining metrics above are receipt-level metrics. Scores have not been calibrated as probabilities.

## Same-test comparison

| Approach | Precision | Recall | F1 | Top-1 | Top-3 | False match | Review | Coverage |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Amount only | 100.0% | 54.1% | 70.2% | 54.1% | 54.1% | 0.0% | 0.0% | 54.1% |
| Multi-feature rules | 100.0% | 73.2% | 84.5% | 89.6% | 97.2% | 0.0% | 26.8% | 100.0% |
| Logistic Regression | 98.5% | 79.6% | 88.0% | 89.1% | 93.7% | 1.25% | 19.1% | 100.0% |
| XGBoost | 99.8% | 83.7% | 91.0% | 96.7% | 99.8% | 0.17% | 16.1% | 100.0% |
| Hybrid rules then XGBoost | 100.0% | 73.2% | 84.5% | 96.7% | 99.8% | 0.0% | 26.8% | 100.0% |

The hybrid keeps the rules' automatic decision policy. XGBoost improves its ranking of unresolved receipts, raising top-1 accuracy from 89.6% to 96.7%, while the automatic F1 stays at 84.5%. The standalone XGBoost policy has higher automatic recall on this synthetic test. This is an observed trade-off, not evidence that the hybrid dominates it. On 701 ambiguous test receipts, hybrid top-1 was 94.4%, automatic recall 60.8% and review rate 39.2%. The unseen-business hybrid check contained 1,110 receipts and measured top-1 96.1%, automatic F1 83.5%, false matching rate 0.0% and review rate 25.0%.

The saved standalone XGBoost candidate PR-AUC is 0.968. Its candidate confusion matrix at the validation-selected score cutoff has 35,834 true negatives, 519 false positives, 14 false negatives and 1,262 true positives. This pair-level matrix differs from the transaction-level final comparison.

Cached candidate decision times for 1,197 test receipts were 0.067 seconds for amount rules, 0.109 seconds for multi-feature rules, 0.015 seconds for Logistic Regression inference and 0.009 seconds for XGBoost inference on this run. The hybrid took 1.60 seconds including candidate retrieval, SQLite fingerprint checks and inference. These scopes differ, so latency comparisons should use the labelled timing chart rather than treating the numbers as identical workloads.

## Allocation and document checks

The separate demo ledger has nine bank rows. Seven rows have known invoice allocations. The bounded allocation planner found an exact cash-to-invoice allocation, including alternatives where applicable, in all seven. All nine rows preserved `allocated cash + unallocated cash = incoming cash`. The incorrect allocation rate was 0/9 and the unallocated amount was correct on 9/9. This is a tiny demonstration fixture.

Pretrained PaddleOCR extracted six checked fields correctly from each of the PNG, JPEG and scanned PDF versions of one synthetic invoice, 18/18 fields. The tested invoice number, date, supplier, customer, GSTIN and total were all correct. A blank invoice text triggered all five required-field warnings. Processing took about 4.0 seconds for PNG, 4.1 for JPEG and 5.3 for scanned PDF after model download. Duplicate screening scored 2/2 known duplicate cases and 1/1 known distinct case correctly. Three-way verification detected a 10-unit quantity discrepancy worth ₹10,000 and did not flag the valid partial-delivery case, 2/2 cases.

The small document and allocation checks establish implementation behavior on generated examples. They do not estimate field accuracy, fraud detection quality or financial accuracy on real documents.

## Artifacts and rerun

`reports/evaluation/final/metrics.json` contains measured values. `approach_comparison.csv`, `approach_decisions.csv`, `allocation_cases.csv` and `document_fields.csv` preserve per-case evidence. PNG charts show approach F1, false matches, manual review, cached-pair processing time and OCR processing time. Existing supervised plots contain feature importance, confusion matrix and precision-recall curve. Run `python scripts/evaluate_final.py` to recompute the final reports without retraining.
