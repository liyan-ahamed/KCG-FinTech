from pathlib import Path
import subprocess
import sys

import pandas as pd
import pytest

from cashbridge_ml.synthetic.generator import Sizes, generate


def check_ledger(tables, sizes):
    b, c, i, t, a = (tables[k] for k in
                     ("businesses", "customers", "invoices", "bank_transactions", "payment_allocations"))
    for frame, key, count in [(b, "business_id", sizes.businesses), (c, "customer_id", sizes.customers),
                              (i, "invoice_id", sizes.invoices), (t, "transaction_id", sizes.transactions)]:
        assert len(frame) == count
        assert frame[key].is_unique and frame[key].notna().all()
    assert set(c.business_id) | set(t.business_id) <= set(b.business_id)
    assert (i.customer_id.map(c.set_index("customer_id").business_id) == i.business_id).all()
    assert (i.due_date >= i.invoice_date).all()
    assert set(t) == {"transaction_id", "business_id", "transaction_date", "transaction_description",
                      "payment_amount_paise", "payment_method", "transaction_reference"}
    assert (t.payment_amount_paise > 0).all()
    assert not a.duplicated(["transaction_id", "invoice_id"]).any()
    ti, ii = t.set_index("transaction_id"), i.set_index("invoice_id")
    assert (a.transaction_id.map(ti.business_id) == a.invoice_id.map(ii.business_id)).all()
    assert (a.transaction_id.map(ti.transaction_date) >= a.invoice_id.map(ii.invoice_date)).all()
    for frame in (i, t, a):
        for col in frame.filter(like="_paise"):
            if len(frame):
                assert pd.api.types.is_integer_dtype(frame[col])
                assert (frame[col] >= 0).all()
    if len(a):
        assert (a.allocated_paise > 0).all()
        cash = a.groupby("transaction_id").allocated_paise.sum()
        assert cash.eq(ti.payment_amount_paise.loc[cash.index]).all()
    for col, document in [("tds_paise", "tds_document"), ("credit_note_paise", "credit_note_document")]:
        assert a[col].gt(0).eq(a[document].fillna("").ne("")).all()
    settled = a.assign(settled=a.allocated_paise + a.tds_paise + a.credit_note_paise)
    totals = settled.groupby("invoice_id").settled.sum()
    assert ii.outstanding_amount_paise.eq(ii.invoice_amount_paise - totals.reindex(ii.index, fill_value=0)).all()
    for _, copies in t[t.transaction_reference.duplicated(keep=False)].groupby("transaction_reference"):
        assert len(copies.drop(columns="transaction_id").drop_duplicates()) == 1
        assert copies.transaction_id.isin(a.transaction_id).sum() == 1


@pytest.mark.parametrize("sizes", [Sizes(1, 1, 1, 1), Sizes(2, 4, 30, 3), Sizes(3, 17, 80, 100)])
def test_sizes_and_determinism(sizes):
    first = generate(13, sizes)
    check_ledger(first, sizes)
    for name, frame in generate(13, sizes).items():
        pd.testing.assert_frame_equal(frame, first[name])
    assert not generate(14, sizes)["bank_transactions"].equals(first["bank_transactions"])


def test_default_export_and_coverage(tmp_path):
    out = tmp_path / "fixture"
    subprocess.run([sys.executable, "-m", "cashbridge_ml.synthetic", "--output", str(out)], check=True)
    tables = {p.stem: pd.read_csv(p) for p in Path(out).glob("*.csv")}
    assert len(tables) == 5
    check_ledger(tables, Sizes())
    a, i, t = (tables[k] for k in ("payment_allocations", "invoices", "bank_transactions"))
    assert set(a.payment_scenario) == {"full", "partial", "instalments", "bundle", "ambiguous",
                                       "gateway", "tds", "credit_note"}
    assert set(a.name_quality) == {"full", "abbreviated", "misspelled", "missing"}
    assert set(a.reference_quality) == {"complete", "incorrect", "incomplete", "missing"}
    edges = a.merge(i, on="invoice_id").merge(t, on=["transaction_id", "business_id"])
    assert set(edges.transaction_date < edges.due_date) == {True, False}
    assert (edges.transaction_date > edges.due_date).any()
    assert (edges.association_source.eq("razorpay_metadata") == edges.payment_method.eq("Razorpay")).all()
    assert (edges.query("payment_scenario == 'partial'").outstanding_amount_paise > 0).all()
    assert (edges.query("payment_scenario != 'partial'").outstanding_amount_paise == 0).all()
    bundles = edges.query("payment_scenario == 'bundle'").groupby("transaction_id")
    assert bundles.invoice_id.nunique().min() == 2 and bundles.customer_id.nunique().max() == 1
    instalments = edges.query("payment_scenario == 'instalments'").groupby("invoice_id")
    assert instalments.transaction_id.nunique().eq(2).all()
    assert t.transaction_reference.duplicated().any()
    assert (~t.transaction_reference.isin(edges.transaction_reference)).any()
    for row in edges.query("payment_scenario == 'ambiguous'").itertuples():
        assert row.transaction_description == "INWARD CREDIT"
        assert ((i.business_id == row.business_id) & (i.customer_id != row.customer_id)
                & (i.outstanding_amount_paise == row.payment_amount_paise)
                & (i.invoice_date <= row.transaction_date)).any()
