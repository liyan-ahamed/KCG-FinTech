from cashbridge_ml.reconciliation.rules import decide


def row(key, **values):
    result = dict(invoice_id=key, invoice_age_days=20, days_from_due=0,
                exact_amount=0, exact_reference=float("nan"), known_payer_match=float("nan"),
                documented_adjustment_match=float("nan"), name_similarity=float("nan"),
                name_tfidf_cosine=float("nan"), payment_balance_ratio=1,
                reference_similarity=float("nan"))
    return result | values


def test_amount_only_never_chooses_between_equal_amounts():
    candidates = [row("I1", exact_amount=1), row("I2", exact_amount=1)]
    result = decide(candidates, "amount")
    assert result.status == "ambiguous match" and result.invoice_id is None
    assert [item["invoice_id"] for item in result.ranked] == ["I1", "I2"]


def test_reference_name_payer_and_partial_rules():
    first = row("I1", exact_reference=1, name_similarity=.9, payment_balance_ratio=.5)
    other = row("I2", exact_amount=1, name_similarity=.4)
    assert decide([other, first]).invoice_id == "I1"
    assert decide([row("I3", known_payer_match=1, exact_amount=1)]).status == "exact match"
    assert decide([row("I4", name_similarity=.95, payment_balance_ratio=.45)]).status == "suggested match"
    assert decide([row("I5", documented_adjustment_match=1, exact_reference=1)]).status == "exact match"


def test_date_and_missing_evidence():
    assert decide([row("future", invoice_age_days=-1)]).status == "unmatched transaction"
    assert decide([row("unknown")]).invoice_id is None
