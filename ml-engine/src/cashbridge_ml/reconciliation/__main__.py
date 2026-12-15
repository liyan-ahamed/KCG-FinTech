"""Export labelled candidates and transaction-level retrieval diagnostics."""
import argparse
from pathlib import Path
from tempfile import TemporaryDirectory

import pandas as pd

from .candidates import CandidatePipeline
from .features import FEATURE_COLUMNS

KEYS = ["business_id", "transaction_id", "invoice_id"]


def run(source, output):
    def read(name, **kwargs):
        return pd.read_csv(source / f"{name}.csv", dtype={"payer_identifier": "string"}, **kwargs)

    bank = read("bank_transactions").sort_values(["transaction_date", "transaction_id"])
    invoices = read("invoices", usecols=lambda col: col != "outstanding_amount_paise")
    pipeline = CandidatePipeline(invoices, read("customers"), read("operational_events"))
    if output.exists():
        raise FileExistsError(f"Choose a fresh output directory: {output}")
    output.parent.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(dir=output.parent) as tmp:
        bundle = Path(tmp) / "export"
        bundle.mkdir()
        # The retrieval pass finishes before the truth file is opened.
        pool_sizes = []
        chunks = []
        for batch in range(0, len(bank), 512):
            rows = []
            for tx in bank.iloc[batch:batch+512].to_dict("records"):
                pairs, eligible = pipeline.for_transaction(tx)
                rows.extend(pairs)
                pool_sizes.append(eligible)
            chunk = Path(tmp) / f"{batch}.pkl"
            pd.DataFrame(rows, columns=[*KEYS, *FEATURE_COLUMNS]).to_pickle(chunk)
            chunks.append(chunk)

        truth = read("payment_allocations", usecols=["transaction_id", "invoice_id"])
        # The synthetic truth schema uses globally unique transaction and invoice IDs.
        truth = truth.merge(bank[["transaction_id", "business_id"]], on="transaction_id",
                            how="left", validate="many_to_one")
        checked = truth.merge(invoices[["business_id", "invoice_id"]], on=["business_id", "invoice_id"],
                              how="left", indicator=True, validate="many_to_one")
        if checked["_merge"].ne("both").any() or truth.duplicated(KEYS).any():
            raise ValueError("Invalid allocation key or cross-business allocation.")
        truth["label"] = 1
        counts = []
        for batch, chunk in enumerate(chunks):
            rows = pd.read_pickle(chunk).merge(truth, how="left", on=KEYS, validate="one_to_one")
            rows["label"] = rows.label.fillna(0).astype("int8")
            rows.to_csv(bundle / "candidate_pairs.csv.gz", index=False, mode="w" if batch == 0 else "a",
                        header=batch == 0, float_format="%.12g")
            counts.append(rows.groupby("transaction_id").label.agg(["size", "sum"]))
        summary = bank[["business_id", "transaction_id", "transaction_date"]].copy()
        summary["eligible_count"] = pool_sizes
        retrieved = pd.concat(counts)
        summary["candidate_count"] = summary.transaction_id.map(retrieved["size"]).fillna(0).astype(int)
        summary["retrieved_true_count"] = summary.transaction_id.map(retrieved["sum"]).fillna(0).astype(int)
        summary["true_invoice_count"] = summary.transaction_id.map(truth.transaction_id.value_counts()).fillna(0).astype(int)
        summary.to_csv(bundle / "retrieval_evaluation.csv", index=False)
        bundle.rename(output)
    print(summary[["eligible_count", "candidate_count", "retrieved_true_count", "true_invoice_count"]].sum())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path("data/raw/synthetic"))
    parser.add_argument("--output", type=Path, default=Path("data/processed/reconciliation"))
    args = parser.parse_args()
    run(args.source, args.output)
