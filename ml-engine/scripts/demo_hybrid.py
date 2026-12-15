"""Print three sample reconciliation recommendations as JSON."""
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import pandas as pd

from cashbridge_ml.reconciliation.hybrid import HybridEngine


def main():
    root = Path(__file__).resolve().parents[1]
    raw = root / "data/raw/synthetic"
    read = lambda name: pd.read_csv(raw / f"{name}.csv")
    bank = read("bank_transactions")
    truth = read("payment_allocations")
    samples = []
    for scenario in ("full", "partial", "ambiguous"):
        key = truth.loc[truth.payment_scenario.eq(scenario), "transaction_id"].iloc[0]
        samples.append(bank.loc[bank.transaction_id.eq(key)].iloc[0].to_dict())
    with TemporaryDirectory() as folder:
        engine = HybridEngine(read("invoices"), read("customers"), read("operational_events"),
                              root / "models/supervised", Path(folder) / "confirmations.sqlite")
        for tx in sorted(samples, key=lambda row: row["transaction_date"]):
            print(json.dumps(engine.recommend(tx), indent=2))


if __name__ == "__main__":
    main()
