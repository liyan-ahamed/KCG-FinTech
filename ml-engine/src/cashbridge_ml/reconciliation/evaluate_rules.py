"""Evaluate both rule baselines against the synthetic allocation truth."""
import argparse
import json
from pathlib import Path
from time import perf_counter

import pandas as pd

from .rules import decide


def score(decisions, eligible):
    subset = decisions.loc[eligible]
    true = subset.true_invoice_count.gt(0)
    predicted = subset.status.eq("exact match")
    correct = predicted & subset.correct
    tp = int(correct.sum())
    fp = int((predicted & ~subset.correct).sum())
    fn = int((true & ~correct).sum())
    precision = tp / (tp + fp) if tp + fp else 0.0
    recall = tp / (tp + fn) if tp + fn else 0.0
    return {
        "transactions": len(subset),
        "top_1_accuracy": int((true & subset.top1_correct).sum()) / int(true.sum()) if true.any() else 0.0,
        "precision": precision, "recall": recall,
        "f1": 2 * precision * recall / (precision + recall) if precision + recall else 0.0,
        "false_matching_rate": fp / len(subset) if len(subset) else 0.0,
        "manual_review_rate": subset.status.isin(["suggested match", "ambiguous match"]).mean(),
        "candidate_retrieval_recall": (
            subset.retrieved_true_count.sum() / subset.true_invoice_count.sum()
            if subset.true_invoice_count.sum() else 0.0),
    }


def evaluate(source, processed, destination):
    bank = pd.read_csv(source / "bank_transactions.csv")
    truth = pd.read_csv(source / "payment_allocations.csv")
    audit = pd.read_csv(processed / "retrieval_evaluation.csv")
    pairs = pd.read_csv(processed / "candidate_pairs.csv.gz")
    gateway_ids = set(truth.loc[truth.association_source.eq("razorpay_metadata"), "transaction_id"])
    gateway_references = set(bank.loc[bank.transaction_id.isin(gateway_ids), "transaction_reference"])
    if not bank.loc[bank.payment_method.eq("Razorpay"), "transaction_reference"].isin(gateway_references).all():
        raise ValueError("Razorpay statement contains an unverified external payment.")
    scenario = truth.groupby("transaction_id").payment_scenario.agg(
        lambda labels: "ambiguous" if any(x in {"ambiguous", "bundle", "partial", "instalments"}
                                         for x in labels) else "straightforward")
    grouped = {key: group.drop(columns="label").to_dict("records")
               for key, group in pairs.groupby("transaction_id", sort=False)}
    reference_by_id = bank.set_index("transaction_id").transaction_reference.to_dict()
    ids_by_reference = truth.assign(bank_reference=truth.transaction_id.map(reference_by_id)).groupby(
        "bank_reference").invoice_id.agg(set).to_dict()
    bank = bank.merge(audit.drop(columns=["business_id", "transaction_date"]), on="transaction_id", validate="one_to_one")
    bank["segment"] = bank.transaction_id.map(scenario).fillna("ambiguous")
    seen = set()
    duplicate = []
    for row in bank.itertuples(index=False):
        key = (row.business_id, row.transaction_reference, row.payment_amount_paise,
               row.transaction_date, row.transaction_description)
        duplicate.append(key in seen)
        seen.add(key)
    bank["duplicate"] = duplicate
    bank["true_invoice_count"] = bank.transaction_reference.map(
        lambda ref: len(ids_by_reference.get(ref, set())))
    bank["retrieved_true_count"] = bank.apply(
        lambda row: len({item["invoice_id"] for item in grouped.get(row.transaction_id, [])}
                        & ids_by_reference.get(row.transaction_reference, set())), axis=1)
    destination.mkdir(parents=True, exist_ok=True)
    metrics = {}
    for method in ("amount", "rules"):
        started = perf_counter()
        output = []
        for row in bank.itertuples(index=False):
            candidates = grouped.get(row.transaction_id, [])
            if row.payment_method == "Razorpay":
                decision = None
                status, chosen, reason, ranked = "excluded Razorpay", None, "known gateway association", []
            elif row.duplicate:
                status, chosen, reason, ranked = "duplicate transaction", None, "repeated bank entry", []
            else:
                decision = decide(candidates, method)
                status, chosen, reason, ranked = (decision.status, decision.invoice_id,
                                                  decision.reason, decision.ranked)
            output.append(dict(
                business_id=row.business_id, transaction_id=row.transaction_id, segment=row.segment,
                status=status, invoice_id=chosen, reason=reason,
                ranked_invoice_ids=json.dumps([item["invoice_id"] for item in ranked]),
                true_invoice_count=row.true_invoice_count,
                top1_correct=bool(ranked and ranked[0]["invoice_id"] in ids_by_reference.get(row.transaction_reference, set())),
                retrieved_true_count=row.retrieved_true_count,
                correct=chosen in ids_by_reference.get(row.transaction_reference, set()) if chosen else False,
            ))
        elapsed = perf_counter() - started
        decisions = pd.DataFrame(output)
        decisions.to_csv(destination / f"{method}_decisions.csv", index=False)
        included = ~decisions.status.isin(["excluded Razorpay", "duplicate transaction"])
        metrics[method] = {"processing_seconds": elapsed,
                           "transactions_per_second": len(bank) / elapsed,
                           "all": score(decisions, included)}
        for segment in ("straightforward", "ambiguous"):
            metrics[method][segment] = score(decisions, included & decisions.segment.eq(segment))
        metrics[method]["excluded_razorpay"] = int(decisions.status.eq("excluded Razorpay").sum())
        metrics[method]["duplicates"] = int(decisions.status.eq("duplicate transaction").sum())
    (destination / "metrics.json").write_text(json.dumps(metrics, indent=2) + "\n")
    return metrics


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path("data/raw/synthetic"))
    parser.add_argument("--processed", type=Path, default=Path("data/processed/reconciliation"))
    parser.add_argument("--output", type=Path, default=Path("reports/evaluation/rule_baselines"))
    args = parser.parse_args()
    print(json.dumps(evaluate(args.source, args.processed, args.output), indent=2))
