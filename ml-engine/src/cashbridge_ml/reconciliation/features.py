"""Numerical features for a single transaction and eligible invoice."""
from dataclasses import dataclass
import re
import unicodedata

import pandas as pd
from rapidfuzz import fuzz
from sklearn.feature_extraction.text import TfidfVectorizer

MISSING = float("nan")
REFERENCE = re.compile(r"\binv[\W_]*(\d+)\b", re.I)
PREFIX = re.compile(r"^(?:(?:neft|imps|rtgs|upi|inward credit|razorpay collection|cr)\b\s*)+")

FEATURE_COLUMNS = (
    "name_similarity", "name_tfidf_cosine", "amount_difference_paise",
    "relative_amount_difference", "exact_amount", "payment_balance_ratio",
    "invoice_age_days", "days_from_due", "reference_similarity", "exact_reference",
    "known_payer_match", "documented_adjustment_match", "verified_line_count",
    "mean_verified_invoice_age_days", "mean_verified_cash_paise",
)


def present(value):
    return value is not None and not pd.isna(value) and str(value).strip() != ""


def clean(value):
    if not present(value):
        return ""
    value = unicodedata.normalize("NFKC", str(value)).casefold()
    return " ".join(re.findall(r"[^\W_]+", value))


def description_parts(description):
    text = unicodedata.normalize("NFKC", str(description)) if present(description) else ""
    references = tuple("inv" + match for match in REFERENCE.findall(text))
    return PREFIX.sub("", clean(REFERENCE.sub(" ", text))).strip(), references


def name_score(payer, name):
    if not payer or not name:
        return MISSING
    words = name.split()
    short = " ".join([words[0], *(w[0] for w in words[1:])])
    return max(fuzz.ratio(payer, name), fuzz.ratio(payer, short)) / 100


class NameCorpus:
    """IDF fitted only on names observed on issued invoices of one tenant."""
    def __init__(self, names):
        self.names = sorted(set(filter(None, names)))
        if self.names:
            self.vectorizer = TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 4))
            self.matrix = self.vectorizer.fit_transform(self.names)

    def similarities(self, payer):
        if not payer or not self.names:
            return {}
        scores = self.matrix @ self.vectorizer.transform([payer]).T
        return dict(zip(self.names, scores.toarray().ravel(), strict=True))


@dataclass
class History:
    lines: int = 0
    total_age: int = 0
    total_cash: int = 0


def pair_features(invoice, day, payment, payer_id, references, fuzzy, cosine, history):
    balance = invoice.balance
    difference = abs(payment - balance) if payment is not None else MISSING
    exact_ref = int(invoice.reference in references) if references and invoice.reference else MISSING
    ref_score = max((fuzz.ratio(ref, invoice.reference) / 100 for ref in references),
                    default=MISSING) if invoice.reference else MISSING
    return dict(
        name_similarity=fuzzy, name_tfidf_cosine=cosine, amount_difference_paise=difference,
        relative_amount_difference=difference / balance,
        exact_amount=int(payment == balance) if payment is not None else MISSING,
        payment_balance_ratio=payment / balance if payment is not None else MISSING,
        invoice_age_days=day - invoice.issued,
        days_from_due=day - invoice.due if invoice.due is not None else MISSING,
        reference_similarity=ref_score, exact_reference=exact_ref,
        known_payer_match=int(payer_id == invoice.payer_id) if payer_id and invoice.payer_id else MISSING,
        documented_adjustment_match=int(payment == balance - invoice.notice)
        if invoice.notice and payment is not None else MISSING,
        verified_line_count=history.lines,
        mean_verified_invoice_age_days=history.total_age / history.lines if history.lines else MISSING,
        mean_verified_cash_paise=history.total_cash / history.lines if history.lines else MISSING,
    )
