"""Replay a synthetic export to materialize its operational event feed."""
import argparse
from pathlib import Path

import pandas as pd

from .generator import Sizes, generate


def export(source, seed):
    tables = {name: pd.read_csv(source / f"{name}.csv") for name in
              ("businesses", "customers", "invoices", "bank_transactions")}
    events = []
    replay = generate(seed, Sizes(*(len(table) for table in tables.values())), ledger_events=events)
    for name, original in tables.items():
        columns = original.columns.drop("outstanding_amount_paise", errors="ignore")
        if not original[columns].astype(str).equals(replay[name][columns].astype(str)):
            raise ValueError(f"{name} differs from the replay. Check seed and source directory.")
    columns = ["business_id", "invoice_id", "recorded_date", "kind", "cash_paise",
               "adjustment_paise", "payment_date"]
    destination = source / "operational_events.csv"
    pd.DataFrame(events, columns=columns).sort_values("recorded_date", kind="stable").to_csv(
        destination, index=False, mode="x")
    print(destination)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, default=Path("data/raw/synthetic"))
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args()
    export(args.source, args.seed)
