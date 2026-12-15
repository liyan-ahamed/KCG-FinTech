"""Deterministic payment matching rules over prediction-time candidate features."""

from dataclasses import dataclass
from math import isfinite

import pandas as pd


STATUSES = ("exact match", "suggested match", "ambiguous match", "unmatched transaction")


def value(row, key, default=0.0):
    result = row.get(key)
    return float(result) if result is not None and pd.notna(result) and isfinite(float(result)) else default


def compatible(row):
    return value(row, "invoice_age_days", -1) >= 0


def rank(row, method="rules"):
    """Rank candidates without consulting labels or future ledger information."""
    if not compatible(row):
        return -1.0
    amount = value(row, "exact_amount") == 1
    adjusted = value(row, "documented_adjustment_match") == 1
    payer = value(row, "known_payer_match") == 1
    reference = value(row, "exact_reference") == 1
    name = value(row, "name_similarity", -1)
    ratio = value(row, "payment_balance_ratio", -1)
    if method == "amount":
        return 1.0 if amount else -1.0
    date_score = max(0.0, 1 - abs(value(row, "days_from_due", 9999)) / 120)
    partial = 0 < ratio < 1
    return (8 * reference + 7 * payer + 4 * amount + 3.5 * adjusted
            + 3 * max(name, 0) + 1.5 * value(row, "name_tfidf_cosine")
            + (1.2 if partial else 0) + 0.3 * date_score)


def evidence(row):
    reference = value(row, "exact_reference") == 1
    payer = value(row, "known_payer_match") == 1
    amount = value(row, "exact_amount") == 1
    adjustment = value(row, "documented_adjustment_match") == 1
    name = value(row, "name_similarity", -1)
    ratio = value(row, "payment_balance_ratio", -1)
    return reference, payer, amount, adjustment, name, ratio


@dataclass(frozen=True)
class Decision:
    status: str
    invoice_id: str | None
    ranked: list[dict]
    reason: str


def decide(candidates, method="rules"):
    if method not in ("rules", "amount"):
        raise ValueError("Unknown baseline.")
    ranked = [dict(row, score=rank(row, method)) for row in candidates if compatible(row)]
    ranked.sort(key=lambda row: (-row["score"], row["invoice_id"]))
    if not ranked:
        return Decision("unmatched transaction", None, [], "no eligible candidates")
    if method == "amount":
        ranked = [row for row in ranked if row["score"] > 0]
        if len(ranked) == 1:
            return Decision("exact match", ranked[0]["invoice_id"], ranked, "unique exact amount")
        if ranked:
            return Decision("ambiguous match", None, ranked, "multiple invoices have the exact amount")
        return Decision("unmatched transaction", None, [], "no exact amount")

    top = ranked[0]
    ref, payer, amount, adjustment, name, ratio = evidence(top)
    next_score = ranked[1]["score"] if len(ranked) > 1 else -1
    lead = top["score"] - next_score
    competing_ref = any(value(row, "exact_reference") == 1 for row in ranked[1:])
    competing_payer = any(value(row, "known_payer_match") == 1 for row in ranked[1:])
    competing_amount = sum(value(row, "exact_amount") == 1 for row in ranked)
    conflicting = (value(top, "exact_reference", -1) == 0 and
                   value(top, "reference_similarity", -1) > 0.9)
    if ((ref and not competing_ref and (amount or adjustment or name >= 0.8 or payer))
            or (payer and not competing_payer and (amount or adjustment or name >= 0.85))
            or (amount and name >= 0.97 and competing_amount == 1 and lead >= 1.5)):
        return Decision("exact match", top["invoice_id"], ranked, "independent strong evidence")
    if (top["score"] >= 4 and lead >= 1.5 and not conflicting
            and (ref or payer or name >= 0.8) and
            (amount or adjustment or (0 < ratio < 1 and name >= 0.9))):
        return Decision("suggested match", top["invoice_id"], ranked, "plausible unique leader")
    if top["score"] < 2:
        return Decision("unmatched transaction", None, ranked, "insufficient evidence")
    return Decision("ambiguous match", None, ranked, "review competing candidates")
