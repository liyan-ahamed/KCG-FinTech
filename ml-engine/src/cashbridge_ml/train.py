"""Train and evaluate reproducible CPU models for candidate association."""
import argparse
import json
from pathlib import Path
from time import perf_counter

import joblib
import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
from sklearn.impute import SimpleImputer
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import (average_precision_score, confusion_matrix, precision_recall_curve,
                             precision_recall_fscore_support)
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler
from xgboost import XGBClassifier

from .reconciliation.features import FEATURE_COLUMNS


def split_transactions(bank, unseen_business="B0010"):
    """Dates are shared across tenants; all rows of a receipt stay together."""
    bank = bank.sort_values(["transaction_date", "transaction_id"]).copy()
    seen = bank.business_id.eq(unseen_business)
    eligible = bank.loc[~seen]
    dates = sorted(eligible.transaction_date.unique())
    train_end, val_end = dates[int(len(dates) * .6)], dates[int(len(dates) * .8)]
    bank["split"] = np.select(
        [seen, bank.transaction_date.lt(train_end), bank.transaction_date.lt(val_end)],
        ["unseen_business", "train", "validation"], default="test")
    return bank, {"train_before": train_end, "validation_before": val_end,
                  "unseen_business": unseen_business}


def transaction_scores(frame, threshold, review_threshold):
    ranked = frame.sort_values(["transaction_id", "score", "invoice_id"],
                               ascending=[True, False, True])
    first = ranked.drop_duplicates("transaction_id").copy()
    # Runner-up score by request, with -1 when there is only one candidate.
    second = ranked.groupby("transaction_id").score.apply(
        lambda values: values.iloc[1] if len(values) > 1 else -1)
    first["runner_up"] = first.transaction_id.map(second)
    first["top1_correct"] = first.label.eq(1)
    first["top3_hit"] = ranked.groupby("transaction_id").label.apply(
        lambda labels: labels.iloc[:3].eq(1).any()).reindex(first.transaction_id).to_numpy()
    first["status"] = np.where(
        (first.score >= threshold) & ((first.score - first.runner_up) >= .15),
        "exact match", np.where(first.score >= review_threshold, "suggested match", "unmatched transaction"))
    return first


def choose_threshold(validation):
    values = np.unique(np.quantile(validation.score, np.linspace(.6, .995, 30)))
    best = None
    for threshold in values:
        review = min(.1, threshold / 2)
        decisions = transaction_scores(validation, threshold, review)
        accepted = decisions.status.eq("exact match")
        tp = int((accepted & decisions.top1_correct).sum())
        fp = int((accepted & ~decisions.top1_correct).sum())
        recall_denominator = int(validation.loc[validation.label.eq(1), "transaction_id"].nunique())
        precision = tp / max(tp + fp, 1)
        recall = tp / max(recall_denominator, 1)
        f1 = 2 * precision * recall / max(precision + recall, 1e-12)
        candidate = (f1, precision, threshold)
        if best is None or candidate > best[0]:
            best = (candidate, float(threshold), float(review))
    return best[1], best[2]


def metrics(frame, audit, threshold, review_threshold):
    decisions = transaction_scores(frame, threshold, review_threshold)
    accepted = decisions.status.eq("exact match")
    tp = int((accepted & decisions.top1_correct).sum())
    fp = int((accepted & ~decisions.top1_correct).sum())
    true_requests = int(audit.true_invoice_count.gt(0).sum())
    fn = true_requests - tp
    precision = tp / max(tp + fp, 1)
    recall = tp / max(true_requests, 1)
    joined = audit.set_index("transaction_id")
    top1 = decisions.set_index("transaction_id").top1_correct.reindex(joined.index, fill_value=False)
    top3 = decisions.set_index("transaction_id").top3_hit.reindex(joined.index, fill_value=False)
    return {
        "candidate_precision": float(precision_recall_fscore_support(
            frame.label, frame.score >= threshold, average="binary", zero_division=0)[0]),
        "candidate_recall": float(precision_recall_fscore_support(
            frame.label, frame.score >= threshold, average="binary", zero_division=0)[1]),
        "candidate_f1": float(precision_recall_fscore_support(
            frame.label, frame.score >= threshold, average="binary", zero_division=0)[2]),
        "pr_auc": float(average_precision_score(frame.label, frame.score)),
        "candidate_confusion_matrix": confusion_matrix(
            frame.label, frame.score >= threshold, labels=[0, 1]).tolist(),
        "top1_accuracy": float(top1.sum() / max(true_requests, 1)),
        "top3_recall": float(top3.sum() / max(true_requests, 1)),
        "precision": precision, "recall": recall,
        "f1": 2 * precision * recall / max(precision + recall, 1e-12),
        "false_matching_rate": fp / len(audit),
        "manual_review_rate": float(decisions.status.eq("suggested match").sum() / len(audit)),
        "candidate_retrieval_recall": float(audit.retrieved_true_count.sum()
                                            / max(audit.true_invoice_count.sum(), 1)),
        "transactions": len(audit),
    }


def main(source, processed, output, unseen_business):
    output.mkdir(parents=True, exist_ok=True)
    bank = pd.read_csv(source / "bank_transactions.csv")
    truth = pd.read_csv(source / "payment_allocations.csv")
    pairs = pd.read_csv(processed / "candidate_pairs.csv.gz")
    audit = pd.read_csv(processed / "retrieval_evaluation.csv")
    gateway = set(truth.loc[truth.association_source.eq("razorpay_metadata"), "transaction_id"])
    bank = bank.sort_values(["transaction_date", "transaction_id"])
    bank["duplicate"] = bank.duplicated(
        ["business_id", "transaction_reference", "payment_amount_paise",
         "transaction_date", "transaction_description"])
    bank = bank.loc[~bank.duplicate & ~bank.transaction_id.isin(gateway)]
    # Gateway copies are also excluded by their method.
    bank = bank.loc[bank.payment_method.ne("Razorpay")]
    bank, boundaries = split_transactions(bank, unseen_business)
    pairs = pairs.merge(bank[["transaction_id", "split"]], on="transaction_id", how="inner",
                        validate="many_to_one")
    audit = audit.merge(bank[["transaction_id", "split"]], on="transaction_id", how="inner",
                        validate="one_to_one")
    scenario = truth.groupby("transaction_id").payment_scenario.agg(
        lambda values: "ambiguous" if any(v in {"ambiguous", "bundle", "partial", "instalments"}
                                         for v in values) else "straightforward")
    audit["segment"] = audit.transaction_id.map(scenario).fillna("ambiguous")
    counts = pairs.groupby("split").label.agg(["count", "sum"])
    balance = float((counts.loc["train", "count"] - counts.loc["train", "sum"])
                    / counts.loc["train", "sum"])
    x = {part: pairs.loc[pairs.split.eq(part), list(FEATURE_COLUMNS)] for part in counts.index}
    y = {part: pairs.loc[pairs.split.eq(part), "label"] for part in counts.index}
    logistic = make_pipeline(SimpleImputer(strategy="median", add_indicator=True, keep_empty_features=True),
                             StandardScaler(), LogisticRegression(
                                 class_weight="balanced", max_iter=500, random_state=42))
    choices = [
        dict(n_estimators=160, max_depth=4, learning_rate=.08, min_child_weight=4),
        dict(n_estimators=240, max_depth=5, learning_rate=.05, min_child_weight=8),
        dict(n_estimators=200, max_depth=3, learning_rate=.1, min_child_weight=3),
    ]
    candidates = [("logistic", logistic)]
    candidates += [(f"xgboost_{i}", XGBClassifier(
        **config, objective="binary:logistic", eval_metric="aucpr", tree_method="hist",
        device="cpu", n_jobs=4, random_state=42, scale_pos_weight=balance))
        for i, config in enumerate(choices)]
    validation_results = {}
    trained = {}
    for name, model in candidates:
        start = perf_counter()
        model.fit(x["train"], y["train"])
        val_scores = model.predict_proba(x["validation"])[:, 1]
        validation_results[name] = {"pr_auc": float(average_precision_score(y["validation"], val_scores)),
                                    "fit_seconds": perf_counter() - start}
        trained[name] = model
    selected_name = max((name for name in trained if name.startswith("xgboost")),
                        key=lambda name: validation_results[name]["pr_auc"])
    reports = {}
    for name in ("logistic", selected_name):
        model = trained[name]
        val = pairs.loc[pairs.split.eq("validation")].copy()
        val["score"] = model.predict_proba(x["validation"])[:, 1]
        threshold, review = choose_threshold(val)
        reports[name] = {"threshold": threshold, "review_threshold": review, "splits": {}}
        for part in ("validation", "test", "unseen_business"):
            frame = pairs.loc[pairs.split.eq(part)].copy()
            start = perf_counter()
            frame["score"] = model.predict_proba(x[part])[:, 1]
            elapsed = perf_counter() - start
            request_audit = audit.loc[audit.split.eq(part)]
            result = metrics(frame, request_audit, threshold, review)
            result["prediction_seconds"] = elapsed
            reports[name]["splits"][part] = {"all": result}
            for segment in ("straightforward", "ambiguous"):
                ids = set(request_audit.loc[request_audit.segment.eq(segment), "transaction_id"])
                subset = frame.loc[frame.transaction_id.isin(ids)]
                reports[name]["splits"][part][segment] = metrics(
                    subset, request_audit.loc[request_audit.segment.eq(segment)], threshold, review)
            if name == selected_name and part == "test":
                frame[["business_id", "transaction_id", "invoice_id", "label", "score"]].to_csv(
                    output / "test_scores.csv.gz", index=False)
                fig, ax = plt.subplots()
                precision, recall, _ = precision_recall_curve(frame.label, frame.score)
                ax.plot(recall, precision)
                ax.set(xlabel="Recall", ylabel="Precision", title="XGBoost test precision–recall")
                fig.savefig(output / "precision_recall.png", dpi=150)
                plt.close(fig)
                fig, ax = plt.subplots()
                ax.imshow(result["candidate_confusion_matrix"], cmap="Blues")
                ax.set(xlabel="Predicted", ylabel="Actual", xticks=[0, 1], yticks=[0, 1],
                       title="Candidate confusion matrix")
                for (r, c), count in np.ndenumerate(result["candidate_confusion_matrix"]):
                    ax.text(c, r, str(count), ha="center", va="center")
                fig.savefig(output / "confusion_matrix.png", dpi=150)
                plt.close(fig)
    model = trained[selected_name]
    importance = pd.Series(model.feature_importances_, index=FEATURE_COLUMNS).sort_values()
    fig, ax = plt.subplots(figsize=(8, 6))
    importance.plot.barh(ax=ax)
    ax.set(xlabel="XGBoost gain importance", title="Feature importance")
    fig.tight_layout()
    fig.savefig(output / "feature_importance.png", dpi=150)
    plt.close(fig)
    fig, ax = plt.subplots()
    names = ["amount", "rules", "logistic", "xgboost"]
    test_ids = set(audit.loc[audit.split.eq("test"), "transaction_id"])
    values = []
    for method in ("amount", "rules"):
        baseline = pd.read_csv(Path("reports/evaluation/rule_baselines") / f"{method}_decisions.csv")
        baseline = baseline.loc[baseline.transaction_id.isin(test_ids)]
        accepted = baseline.status.eq("exact match")
        tp = int((accepted & baseline.correct).sum())
        fp = int((accepted & ~baseline.correct).sum())
        true_count = int(audit.loc[audit.split.eq("test"), "true_invoice_count"].gt(0).sum())
        precision = tp / max(tp + fp, 1)
        recall = tp / max(true_count, 1)
        values.append(2 * precision * recall / max(precision + recall, 1e-12))
    values += [
              reports["logistic"]["splits"]["test"]["all"]["f1"],
              reports[selected_name]["splits"]["test"]["all"]["f1"]]
    ax.bar(names, values)
    comparison = dict(zip(names, values, strict=True))
    (output / "comparison.json").write_text(json.dumps(comparison, indent=2))
    ax.set(ylabel="Transaction F1", title="Baseline comparison")
    fig.savefig(output / "comparison.png", dpi=150)
    plt.close(fig)
    model_dir = Path("models/supervised")
    model_dir.mkdir(parents=True, exist_ok=True)
    joblib.dump(model, model_dir / "xgboost.joblib")
    joblib.dump(logistic, model_dir / "logistic_pipeline.joblib")
    (output / "feature_schema.json").write_text(json.dumps(list(FEATURE_COLUMNS), indent=2))
    (model_dir / "feature_schema.json").write_text(json.dumps(list(FEATURE_COLUMNS), indent=2))
    config = dict(selected=selected_name, candidates=choices, class_weight=balance,
                  boundaries=boundaries, random_seed=42, validation=validation_results,
                  threshold_policy="validation transaction F1; score is uncalibrated")
    (output / "configuration.json").write_text(json.dumps(config, indent=2))
    (model_dir / "configuration.json").write_text(json.dumps(config, indent=2))
    (output / "metrics.json").write_text(json.dumps(reports, indent=2))
    (model_dir / "metrics.json").write_text(json.dumps(reports, indent=2))
    (output / "class_balance.csv").write_text(counts.to_csv())
    print(json.dumps({"selected": selected_name, "test": reports[selected_name]["splits"]["test"]["all"],
                      "unseen_business": reports[selected_name]["splits"]["unseen_business"]["all"]}, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--source", type=Path, default=Path("data/raw/synthetic"))
    parser.add_argument("--processed", type=Path, default=Path("data/processed/reconciliation"))
    parser.add_argument("--output", type=Path, default=Path("reports/evaluation/supervised"))
    parser.add_argument("--unseen-business", default="B0010")
    args = parser.parse_args()
    main(args.source, args.processed, args.output, args.unseen_business)
