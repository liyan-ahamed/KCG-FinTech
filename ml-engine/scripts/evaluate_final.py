"""Measure the held-out hybrid and the separate document/allocation demos."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import pandas as pd

from cashbridge_ml.documents.duplicates import DocumentRecord, find_duplicates
from cashbridge_ml.documents.extract import PaddleAdapter, extract_document, parse_text
from cashbridge_ml.reconciliation.allocation import AllocationPlanner
from cashbridge_ml.reconciliation.hybrid import HybridEngine
from cashbridge_ml.train import split_transactions
from cashbridge_ml.verification.three_way import verify

ROOT = Path(__file__).resolve().parents[1]
REPORT = ROOT / "reports/evaluation/final"
REPORT.mkdir(parents=True, exist_ok=True)


def read(folder, name):
    return pd.read_csv(folder / f"{name}.csv")


def bank_subset(source):
    bank = read(source, "bank_transactions").sort_values(["transaction_date", "transaction_id"])
    truth = read(source, "payment_allocations")
    gateway = set(truth.loc[truth.association_source.eq("razorpay_metadata"), "transaction_id"])
    bank = bank.loc[~bank.duplicated(["business_id", "transaction_reference", "payment_amount_paise",
                                     "transaction_date", "transaction_description"])]
    bank = bank.loc[~bank.transaction_id.isin(gateway) & bank.payment_method.ne("Razorpay")]
    return split_transactions(bank)[0]


def summarize(rows):
    cases = pd.DataFrame(rows)
    positive = cases.has_truth
    auto = cases.status.eq("exact match")
    correct_auto = auto & cases.top1_correct
    tp, fp = int(correct_auto.sum()), int((auto & ~cases.top1_correct).sum())
    precision = tp / max(tp + fp, 1)
    recall = tp / max(int(positive.sum()), 1)
    return dict(transactions=len(cases), positive_transactions=int(positive.sum()),
                precision=precision, recall=recall,
                f1=2*precision*recall/max(precision+recall, 1e-12),
                top1_accuracy=int((positive & cases.top1_correct).sum())/max(int(positive.sum()), 1),
                top3_candidate_recall=int((positive & cases.top3_hit).sum())/max(int(positive.sum()), 1),
                false_matching_rate=fp/len(cases),
                manual_review_rate=float(cases.status.isin(["suggested match", "ambiguous match"]).mean()),
                recommendation_coverage=float(cases.status.ne("unmatched transaction").mean()))


def payment_evaluation():
    source = ROOT / "data/raw/synthetic"
    bank = bank_subset(source)
    truth = read(source, "payment_allocations")
    references = read(source, "bank_transactions").set_index("transaction_id").transaction_reference
    truth_ids = truth.assign(bank_reference=truth.transaction_id.map(references)).groupby(
        "bank_reference").invoice_id.agg(set).to_dict()
    scenario = truth.assign(bank_reference=truth.transaction_id.map(references)).groupby(
        "bank_reference").payment_scenario.agg(
        lambda values: "ambiguous" if any(value in {"ambiguous", "bundle", "partial", "instalments"}
                                          for value in values) else "straightforward")
    records = []
    timing = {}
    for split in ("test", "unseen_business"):
        subset = bank.loc[bank.split.eq(split)]
        with TemporaryDirectory() as folder:
            engine = HybridEngine(read(source, "invoices"), read(source, "customers"),
                                  read(source, "operational_events"),
                                  ROOT / "models/supervised", Path(folder) / "confirmations.sqlite")
            started = perf_counter()
            for tx in subset.to_dict("records"):
                recommendation = engine.recommend(tx)
                ids = recommendation["suggested_invoice_ids"]
                actual = truth_ids.get(tx["transaction_reference"], set())
                records.append(dict(split=split, transaction_id=tx["transaction_id"],
                                    segment=scenario.get(tx["transaction_reference"], "ambiguous"),
                                    status=recommendation["recommendation_status"],
                                    ranked_invoice_ids=json.dumps(ids),
                                    has_truth=bool(actual),
                                    top1_correct=bool(ids and ids[0] in actual),
                                    top3_hit=bool(set(ids) & actual)))
            timing[split] = perf_counter()-started
    cases = pd.DataFrame(records)
    cases.to_csv(REPORT / "hybrid_decisions.csv", index=False)
    results = {split: {segment: summarize(cases.loc[cases.split.eq(split) &
                                                    (cases.segment.eq(segment) if segment != "all" else True)].to_dict("records"))
                       for segment in ("all", "straightforward", "ambiguous")}
               for split in timing}
    for split, seconds in timing.items():
        results[split]["processing_seconds_including_retrieval"] = seconds
    return results


def comparable_approaches():
    """Score all five methods against the same receipt identity and test requests."""
    import joblib
    from cashbridge_ml.train import transaction_scores
    source = ROOT / "data/raw/synthetic"
    bank = bank_subset(source)
    bank = bank.loc[bank.split.eq("test")].copy()
    truth = read(source, "payment_allocations")
    all_bank = read(source, "bank_transactions")
    references = all_bank.set_index("transaction_id").transaction_reference
    truth_by_ref = truth.assign(bank_reference=truth.transaction_id.map(references)).groupby(
        "bank_reference").invoice_id.agg(set).to_dict()
    scenario = truth.assign(bank_reference=truth.transaction_id.map(references)).groupby(
        "bank_reference").payment_scenario.agg(
        lambda values: "ambiguous" if any(value in {"ambiguous", "bundle", "partial", "instalments"}
                                          for value in values) else "straightforward")
    bank["segment"] = bank.transaction_reference.map(scenario).fillna("ambiguous")
    pairs = pd.read_csv(ROOT / "data/processed/reconciliation/candidate_pairs.csv.gz")
    pairs = pairs.loc[pairs.transaction_id.isin(bank.transaction_id)]
    schema = json.loads((ROOT / "models/supervised/feature_schema.json").read_text())
    saved = json.loads((ROOT / "models/supervised/metrics.json").read_text())
    records = []
    for method in ("amount", "rules", "logistic", "xgboost"):
        if method in ("amount", "rules"):
            decisions = pd.read_csv(ROOT / f"reports/evaluation/rule_baselines/{method}_decisions.csv")
            decisions = decisions.loc[decisions.transaction_id.isin(bank.transaction_id)]
            recommendations = decisions.set_index("transaction_id")
        else:
            key = "logistic" if method == "logistic" else "xgboost_2"
            filename = "logistic_pipeline.joblib" if method == "logistic" else "xgboost.joblib"
            model = joblib.load(ROOT / "models/supervised" / filename)
            scored = pairs.copy()
            scored["score"] = model.predict_proba(scored[schema])[:, 1]
            chosen = transaction_scores(scored, saved[key]["threshold"],
                                        saved[key]["review_threshold"])
            ranking = scored.sort_values(["transaction_id", "score", "invoice_id"],
                                         ascending=[True, False, True]).groupby("transaction_id").invoice_id.agg(list)
            chosen["ranked_invoice_ids"] = chosen.transaction_id.map(ranking).map(json.dumps)
            recommendations = chosen.set_index("transaction_id")
        for tx in bank.itertuples():
            actual = truth_by_ref.get(tx.transaction_reference, set())
            if tx.transaction_id in recommendations.index:
                decision = recommendations.loc[tx.transaction_id]
                ids = json.loads(decision.ranked_invoice_ids)
                status = decision.status
            else:
                ids, status = [], "unmatched transaction"
            records.append(dict(method=method, transaction_id=tx.transaction_id,
                                segment=tx.segment, status=status, has_truth=bool(actual),
                                top1_correct=bool(ids and ids[0] in actual),
                                top3_hit=bool(set(ids[:3]) & actual)))
    hybrid = pd.read_csv(REPORT / "hybrid_decisions.csv")
    for row in hybrid.loc[hybrid.split.eq("test")].itertuples():
        records.append(dict(method="hybrid", transaction_id=row.transaction_id,
                            segment=row.segment, status=row.status, has_truth=row.has_truth,
                            top1_correct=row.top1_correct, top3_hit=row.top3_hit))
    frame = pd.DataFrame(records)
    frame.to_csv(REPORT / "approach_decisions.csv", index=False)
    summaries = []
    for (method, segment), group in frame.groupby(["method", "segment"]):
        summaries.append(dict(method=method, segment=segment, **summarize(group.to_dict("records"))))
    for method, group in frame.groupby("method"):
        summaries.append(dict(method=method, segment="all", **summarize(group.to_dict("records"))))
    summary = pd.DataFrame(summaries)
    summary.to_csv(REPORT / "approach_comparison.csv", index=False)
    return summary

def allocation_evaluation():
    source = ROOT / "data/demo/ledger"
    bank = read(source, "bank_transactions").sort_values(["transaction_date", "transaction_id"])
    truth = read(source, "payment_allocations")
    truth_rows = {key: {(row.invoice_id, int(row.allocated_paise)) for row in group.itertuples()}
                  for key, group in truth.groupby("transaction_id")}
    records = []
    with TemporaryDirectory() as folder:
        engine = HybridEngine(read(source, "invoices"), read(source, "customers"),
                              read(source, "operational_events"),
                              ROOT / "models/supervised", Path(folder) / "confirmations.sqlite")
        planner = AllocationPlanner(engine)
        for tx in bank.to_dict("records"):
            result = planner.recommend(tx)
            expected = truth_rows.get(tx["transaction_id"], set())
            proposed = {(line["invoice_id"], int(line["allocation_amount_paise"]))
                        for line in result["recommended_allocations"]}
            alternatives = [{(line["invoice_id"], int(line["allocation_amount_paise"])) for line in group}
                            for group in result["alternative_allocations"]]
            true_unallocated = 0 if expected else int(tx["payment_amount_paise"])
            records.append(dict(transaction_id=tx["transaction_id"],
                                status=result["recommendation_status"],
                                exact_allocation=proposed == expected or expected in alternatives,
                                correct_combination={key for key, _ in proposed} == {key for key, _ in expected}
                                or any({key for key, _ in group} == {key for key, _ in expected}
                                       for group in alternatives),
                                incorrect_allocation=bool(proposed and not expected and
                                                          result["recommendation_status"] not in
                                                          ("duplicate transaction", "previously reconciled payment")),
                                unallocated_correct=result["unallocated_payment_amount_paise"] == true_unallocated,
                                financial_consistency=sum(line["allocation_amount_paise"] for line in result["recommended_allocations"])
                                + result["unallocated_payment_amount_paise"] == tx["payment_amount_paise"]))
    frame = pd.DataFrame(records)
    frame.to_csv(REPORT / "allocation_cases.csv", index=False)
    allocatable = frame.loc[frame.transaction_id.isin(truth.transaction_id)]
    return dict(cases=len(frame), allocatable_cases=len(allocatable),
                exact_allocation_accuracy=float(allocatable.exact_allocation.mean()),
                correct_invoice_combination_rate=float(allocatable.correct_combination.mean()),
                incorrect_allocation_rate=float(frame.incorrect_allocation.mean()),
                unallocated_amount_accuracy=float(frame.unallocated_correct.mean()),
                financial_consistency_rate=float(frame.financial_consistency.mean()))


def document_evaluation():
    folder = ROOT / "data/demo/documents"
    expected = {"invoice_number": "INV-2048", "invoice_date": "2025-06-05",
                "supplier_name": "Neel Packaging", "customer_name": "Tara Retail",
                "gstin": "27ABCDE1234F1Z5", "total_invoice_amount_paise": 590000}
    ocr = PaddleAdapter()
    rows = []
    for suffix, mime in (("pdf", "application/pdf"), ("png", "image/png"), ("jpg", "image/jpeg")):
        path = folder / f"invoice_scanned.{suffix}"
        start = perf_counter()
        parsed = extract_document(path.read_bytes(), mime, ocr=ocr)
        elapsed = perf_counter()-start
        for field, target in expected.items():
            actual = getattr(parsed, field)
            rows.append(dict(document=path.name, field=field, expected=str(target), actual=str(actual),
                             correct=str(actual) == str(target), seconds=elapsed))
    field_rows = pd.DataFrame(rows)
    field_rows.to_csv(REPORT / "document_fields.csv", index=False)
    clean = (folder / "invoice_clean.pdf").read_bytes()
    near = (folder / "invoice_near_duplicate.pdf").read_bytes()
    first = DocumentRecord.from_bytes("D1", "B1", "invoice", extract_document(clean,"application/pdf"), clean)
    second = DocumentRecord.from_bytes("D2", "B1", "invoice", extract_document(near,"application/pdf"), near)
    unrelated = DocumentRecord.from_bytes("D3", "B1", "invoice", extract_document(
        (folder / "supplier_invoice.pdf").read_bytes(), "application/pdf"),
        (folder / "supplier_invoice.pdf").read_bytes())
    duplicate_cases = [(first, [second], True), (second, [first], True),
                       (unrelated, [first], False)]
    tp = fp = fn = 0
    for new, peers, truth in duplicate_cases:
        predicted = bool(find_duplicates(new, peers)["potential_matches"])
        tp += predicted and truth
        fp += predicted and not truth
        fn += not predicted and truth
    from cashbridge_ml.verification.three_way import verify
    base = dict(purchase_order=dict(reference="PO-71", business_id="B1", lines=[dict(
                    description="Steel Bracket", quantity="100", unit_price_paise=100000)]),
                delivery_receipt=dict(reference="GRN-71", business_id="B1", lines=[dict(
                    description="Steel Bracket", quantity="90")]),
                supplier_invoice=dict(reference="INV-71", business_id="B1", lines=[dict(
                    description="Steel Bracket", quantity="100", unit_price_paise=100000)]))
    discrepancy = verify(base)
    clean_case = json.loads(json.dumps(base))
    clean_case["supplier_invoice"]["lines"][0]["quantity"] = "90"
    clean_result = verify(clean_case)
    correct = any(item["discrepancy_type"] == "excess_quantity" for item in discrepancy["discrepancies"])
    correct += not any(item["discrepancy_type"] == "excess_quantity" for item in clean_result["discrepancies"])
    return dict(field_accuracy=float(field_rows.correct.mean()), measured_fields=len(field_rows),
                missing_field_detection=float(len([issue for issue in parse_text("").issues if issue.startswith("Missing")]) == 5),
                document_processing_seconds=field_rows.groupby("document").seconds.first().to_dict(),
                duplicate_precision=tp/max(tp+fp,1), duplicate_recall=tp/max(tp+fn,1),
                duplicate_cases=len(duplicate_cases),
                three_way_discrepancy_accuracy=correct/2, three_way_cases=2)


def charts(hybrid, comparison):
    order = ["amount", "rules", "logistic", "xgboost", "hybrid"]
    comparisons = comparison.loc[comparison.segment.eq("all")].set_index("method").f1.to_dict()
    fig, ax = plt.subplots(figsize=(8, 4))
    ax.bar(order, [comparisons[name] for name in order])
    ax.set(ylabel="Automatic transaction F1", title="Same chronological test set", ylim=(0, 1))
    fig.tight_layout()
    fig.savefig(REPORT / "approach_f1.png", dpi=180)
    plt.close(fig)
    fig, ax = plt.subplots(figsize=(7, 4))
    names = ["amount", "rules", "logistic", "xgboost", "hybrid"]
    ml = json.loads((ROOT / "reports/evaluation/supervised/metrics.json").read_text())
    rules = {method: pd.read_csv(ROOT / f"reports/evaluation/rule_baselines/{method}_decisions.csv")
             for method in ("amount", "rules")}
    test_ids = set(bank_subset(ROOT / "data/raw/synthetic").query("split == 'test'").transaction_id)
    review = [float(comparison.loc[(comparison.method.eq(name)) &
              (comparison.segment.eq("all")), "manual_review_rate"].iloc[0]) for name in names]
    ax.bar(names, review)
    ax.set(ylabel="Manual review share", title="Same chronological test set", ylim=(0, 1))
    fig.tight_layout()
    fig.savefig(REPORT / "manual_review.png", dpi=180)
    plt.close(fig)
    wrong = [float(comparison.loc[(comparison.method.eq(name)) &
             (comparison.segment.eq("all")), "false_matching_rate"].iloc[0]) for name in names]
    fig, ax = plt.subplots(figsize=(7, 4))
    ax.bar(names, wrong)
    ax.set(ylabel="Wrong automatic matches / test transactions", title="False matching rate")
    fig.tight_layout()
    fig.savefig(REPORT / "false_matching.png", dpi=180)
    plt.close(fig)
    # Cached-pair decision time is measured separately from end-to-end hybrid time.
    from cashbridge_ml.reconciliation.rules import decide
    import joblib
    pairs = pd.read_csv(ROOT / "data/processed/reconciliation/candidate_pairs.csv.gz")
    pairs = pairs.loc[pairs.transaction_id.isin(test_ids)]
    grouped = [group.to_dict("records") for _, group in pairs.groupby("transaction_id")]
    durations = []
    for method in ("amount", "rules"):
        start = perf_counter()
        for group in grouped:
            decide(group, method)
        durations.append(perf_counter() - start)
    features = json.loads((ROOT / "models/supervised/feature_schema.json").read_text())
    for filename in ("logistic_pipeline.joblib", "xgboost.joblib"):
        model = joblib.load(ROOT / "models/supervised" / filename)
        start = perf_counter()
        model.predict_proba(pairs[features])
        durations.append(perf_counter() - start)
    fig, ax = plt.subplots(figsize=(7, 4))
    ax.bar(names[:4], durations)
    ax.set(ylabel="Seconds on cached test candidates", title="Decision and inference time")
    fig.tight_layout()
    fig.savefig(REPORT / "processing_time.png", dpi=180)
    plt.close(fig)
    (REPORT / "processing_time.json").write_text(json.dumps(dict(zip(names[:4], durations)), indent=2))
    fig, ax = plt.subplots(figsize=(7, 4))
    document = pd.read_csv(REPORT / "document_fields.csv")
    seconds = document.groupby("document").seconds.first()
    ax.bar(seconds.index, seconds.values)
    ax.set(ylabel="Seconds", title="Pretrained OCR processing time")
    ax.tick_params(axis="x", labelrotation=20)
    fig.tight_layout()
    fig.savefig(REPORT / "document_processing.png", dpi=180)
    plt.close(fig)


if __name__ == "__main__":
    hybrid = payment_evaluation()
    allocation = allocation_evaluation()
    documents = document_evaluation()
    comparison = comparable_approaches()
    charts(hybrid, comparison)
    result = dict(hybrid=hybrid, allocation=allocation, documents=documents,
                  comparable_approaches=comparison.loc[comparison.segment.eq("all")].to_dict("records"))
    (REPORT / "metrics.json").write_text(json.dumps(result, indent=2))
    print(json.dumps(result, indent=2))
