import pandas as pd

from cashbridge_ml.train import split_transactions, choose_threshold, transaction_scores


def test_grouped_chronological_split_and_holdout():
    days = pd.date_range("2025-01-01", periods=10).astype(str)
    rows = [{"business_id": "A", "transaction_id": f"T{i}", "transaction_date": day}
            for i, day in enumerate(days)]
    rows += [dict(rows[3]), {"business_id": "B", "transaction_id": "B1",
                             "transaction_date": days[3]}]
    split, boundaries = split_transactions(pd.DataFrame(rows), "B")
    assert split.groupby("transaction_id").split.nunique().eq(1).all()
    assert split.loc[split.business_id.eq("B"), "split"].eq("unseen_business").all()
    assert boundaries["train_before"] < boundaries["validation_before"]


def test_validation_threshold_is_stable_and_ranking_keeps_group():
    frame = pd.DataFrame([
        ("T1", "I1", 1, .9), ("T1", "I2", 0, .2),
        ("T2", "I3", 0, .6), ("T2", "I4", 1, .1)],
        columns=["transaction_id", "invoice_id", "label", "score"])
    threshold, review = choose_threshold(frame)
    decisions = transaction_scores(frame, threshold, review)
    assert len(decisions) == 2
    assert 0 <= review <= threshold <= 1
