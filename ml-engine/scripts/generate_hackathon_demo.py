"""Make a small, isolated bank and document demonstration with seed 2027."""
from pathlib import Path

import pandas as pd

from cashbridge_ml.synthetic.generator import Sizes, generate

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "data/demo/ledger"


def main():
    if OUTPUT.exists():
        raise FileExistsError("Demo ledger already exists; move it before regenerating")
    events = []
    tables = generate(2027, Sizes(2, 20, 200, 300), ledger_events=events)
    bank = tables["bank_transactions"]
    truth = tables["payment_allocations"]
    chosen = []
    for scenario, filter_column, filter_value in [
        ("ambiguous", None, None), ("full", "name_quality", "abbreviated"),
        ("partial", "reference_quality", "missing"), ("bundle", None, None),
        ("tds", None, None), ("gateway", None, None)]:
        records = truth.loc[truth.payment_scenario.eq(scenario)]
        if filter_column:
            records = records.loc[records[filter_column].eq(filter_value)]
        chosen.append(records.transaction_id.iloc[0])
    unallocated = bank.loc[~bank.transaction_id.isin(truth.transaction_id)]
    copies = unallocated.loc[unallocated.transaction_reference.isin(
        bank.loc[bank.transaction_id.isin(chosen), "transaction_reference"])]
    if copies.empty:
        original = bank.loc[bank.transaction_id.isin(truth.transaction_id)]
        copies = unallocated.loc[unallocated.transaction_reference.isin(original.transaction_reference)]
        chosen.append(original.loc[original.transaction_reference.eq(copies.iloc[0].transaction_reference),
                                   "transaction_id"].iloc[0])
    chosen.append(copies.transaction_id.iloc[0])
    unrelated = unallocated.loc[~unallocated.transaction_reference.isin(
        bank.loc[bank.transaction_id.isin(truth.transaction_id), "transaction_reference"])]
    chosen.append(unrelated.transaction_id.iloc[0])
    selected_bank = bank.loc[bank.transaction_id.isin(chosen)].sort_values(
        ["transaction_date", "transaction_id"])
    selected_truth = truth.loc[truth.transaction_id.isin(chosen)]
    OUTPUT.mkdir(parents=True)
    for name, frame in tables.items():
        if name == "bank_transactions":
            frame = selected_bank
        elif name == "payment_allocations":
            frame = selected_truth
        frame.to_csv(OUTPUT / f"{name}.csv", index=False)
    pd.DataFrame(events).to_csv(OUTPUT / "operational_events.csv", index=False)
    print(f"{len(selected_bank)} bank rows, {len(tables['invoices'])} invoices, seed 2027")


if __name__ == "__main__":
    main()
