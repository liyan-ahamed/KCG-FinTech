"""Run the isolated 2027 ledger and synthetic document walkthrough."""
import argparse
import json
from pathlib import Path
from tempfile import TemporaryDirectory

import pandas as pd

from cashbridge_ml.documents.duplicates import DocumentRecord, find_duplicates
from cashbridge_ml.documents.extract import PaddleAdapter, extract_document
from cashbridge_ml.reconciliation.allocation import AllocationPlanner
from cashbridge_ml.reconciliation.hybrid import HybridEngine
from cashbridge_ml.verification.three_way import verify

ROOT = Path(__file__).resolve().parents[1]
LEDGER = ROOT / "data/demo/ledger"
DOCUMENTS = ROOT / "data/demo/documents"


def main(core=False):
    read = lambda name: pd.read_csv(LEDGER / f"{name}.csv")
    bank = read("bank_transactions").sort_values(["transaction_date", "transaction_id"])
    truth = read("payment_allocations")
    print("Step 1: Loaded", len(read("invoices")), "invoice records")
    print("Step 2: Imported", len(bank), "synthetic statement entries")
    with TemporaryDirectory() as folder:
        engine = HybridEngine(read("invoices"), read("customers"), read("operational_events"),
                              ROOT / "models/supervised", Path(folder) / "confirmations.sqlite")
        planner = AllocationPlanner(engine)
        proposals = {}
        for tx in bank.to_dict("records"):
            if tx["payment_method"] == "Razorpay":
                tx["known_gateway_invoice_ids"] = truth.loc[
                    truth.transaction_id.eq(tx["transaction_id"]), "invoice_id"].tolist()
            result = planner.recommend(tx)
            proposals[tx["transaction_id"]] = result
            print("Step 3–6:", tx["transaction_id"], "matching", result["initial_recommendation_status"],
                  "allocation", result["recommendation_status"],
                  "allocations", [line["invoice_id"] for line in result["recommended_allocations"]],
                  "unallocated paise", result["unallocated_payment_amount_paise"])
        partial_id = truth.loc[truth.payment_scenario.eq("partial"), "transaction_id"].iloc[0]
        selected = proposals[partial_id]
        if selected["recommended_allocations"]:
            allocation = selected["recommended_allocations"][0]
        else:
            true_line = truth.loc[truth.transaction_id.eq(partial_id)].iloc[0]
            allocation = {"invoice_id": true_line.invoice_id, "allocation_amount_paise": int(true_line.allocated_paise)}
        tx = bank.loc[bank.transaction_id.eq(partial_id)].iloc[0]
        result = engine.confirm(dict(transaction_id=partial_id, business_id=tx.business_id,
                                     accountant_id="demo-accountant",
                                     allocations=[dict(invoice_id=allocation["invoice_id"],
                                                       amount_paise=allocation["allocation_amount_paise"])]))
        print("Step 7: Accountant confirmation recorded", json.dumps(result))
    if core:
        return
    ocr = PaddleAdapter()
    scanned = (DOCUMENTS / "invoice_scanned.png").read_bytes()
    invoice = extract_document(scanned, "image/png", ocr=ocr)
    print("Step 8: Scanned invoice", invoice.invoice_number, invoice.total_invoice_amount_paise,
          "issues", invoice.issues)
    first_bytes = (DOCUMENTS / "invoice_clean.pdf").read_bytes()
    second_bytes = (DOCUMENTS / "invoice_near_duplicate.pdf").read_bytes()
    first = DocumentRecord.from_bytes("D1", "B0001", "invoice",
                                      extract_document(first_bytes, "application/pdf"), first_bytes)
    second = DocumentRecord.from_bytes("D2", "B0001", "invoice",
                                       extract_document(second_bytes, "application/pdf"), second_bytes)
    print("Step 9: Duplicate review", find_duplicates(second, [first])["duplicate_status"])
    def lines(name, kind):
        parsed = extract_document((DOCUMENTS / f"{name}.pdf").read_bytes(),
                                  "application/pdf", kind)
        return [dict(description=line.description, quantity=line.quantity,
                     unit_price_paise=line.unit_price_paise)
                for line in parsed.product_lines]
    verification = verify(dict(
        purchase_order=dict(reference="PO-71", business_id="B0001",
                            lines=lines("purchase_order", "purchase_order")),
        delivery_receipt=dict(reference="GRN-71", business_id="B0001",
                              lines=lines("delivery_receipt", "delivery_receipt")),
        supplier_invoice=dict(reference="INV-PO71", business_id="B0001",
                              lines=lines("supplier_invoice", "invoice"))))
    print("Step 10: Three-way discrepancies", [(item["discrepancy_type"],
            item["potential_financial_impact_paise"]) for item in verification["discrepancies"]])


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--core", action="store_true", help="Skip document examples for a short live demo")
    args = parser.parse_args()
    main(args.core)
