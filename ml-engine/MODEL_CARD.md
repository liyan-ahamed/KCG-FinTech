# CashBridge candidate matcher model card

## Purpose and users

The model ranks a candidate invoice for an imported bank credit. It helps accountants investigate receivables. It does not allocate cash, approve documents or update accounting records. A pair receives label 1 when verified allocation truth links that transaction to that invoice, otherwise 0.

## Model and inputs

The selected model is an XGBoost CPU histogram classifier, `xgboost_2`, with 200 trees, depth 3, learning rate 0.1 and minimum child weight 3. It uses the 15 numerical features in `models/supervised/feature_schema.json`, including text similarity, amount ratios, dates, references, documented adjustments and prior verified payment patterns. The model sees no raw customer IDs or allocation labels. The features are customer-name fuzzy similarity, character TF-IDF cosine, absolute and relative amount gap, exact amount, payment-to-balance ratio, days since invoice, days from due date, reference similarity, exact reference, known payer-ID match where supplied, documented-adjustment compatibility, prior verified line count, mean prior invoice age and mean prior cash amount. Missing values are handled by XGBoost. Its numeric output is an uncalibrated ranking score.

## Training data and validation

The fixture consists of 10 synthetic businesses, 10,000 invoices and 12,000 bank rows generated with seed 42. Candidate generation yielded about 365,400 pairs. Candidate pairs from one transaction stay in one split. Earlier dates train, later dates select among three XGBoost settings and the decision thresholds, and the final dates form an untouched test. Business B0010 is withheld for a separate generalisation check. The positive class is sparse, so training uses `scale_pos_weight` based on training-class balance. Logistic Regression provides a separate linear baseline.

## Measured results

On the chronological test, candidate PR-AUC was 0.968. The candidate confusion matrix at the selected cutoff was TN 35,834, FP 519, FN 14, TP 1,262. Transaction top-1 accuracy was 96.7% and top-3 candidate recall was 99.8%. Automatic recommendation precision was 98.2%, recall 83.6%, F1 90.3%, false matching rate 1.50% and manual review rate 16.1%. On the unseen-business check, automatic F1 was 86.7%. These are the standalone model's saved test measurements. The final report also measures the rule-first hybrid on the same economic receipt basis.

## Decision policy

The validation-selected XGBoost recommendation cutoff is 0.5214, with a lower review cutoff of 0.1. A top candidate also needs a score lead of 0.15 over the runner-up. These cutoffs operate on uncalibrated scores. The hybrid engine first applies deterministic rules, then uses the model for unresolved transactions. An accountant confirms any proposed allocation.

## Limits and maintenance

Synthetic customer names, reference formats and payment patterns are simpler than real bank statements. OCR, disputed payments, bank reversals and evolving customer masters are outside the model's training distribution. Candidate retrieval can miss the true invoice, which sets an upper limit on recall. The held-out business has prior verified history available at its transaction dates, so this is not a cold-start experiment. Production needs labelled real outcomes, monitoring by business and payment type, calibration work if probability estimates are needed, and renewed validation before threshold changes. Synthetic-data performance demonstrates prototype function and does not establish real-world financial accuracy.
