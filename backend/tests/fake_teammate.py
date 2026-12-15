"""Test doubles standing in for the ML teammate's packages. Fictional, for tests only.

They exercise the integration contract; they are not models and produce no real scores.
"""

from uuid import uuid4

from app.integrations.matching import MatchInput


class _GoodMatcher:
    model_version = "fake-xgb-0.0-test"

    def __init__(self, path=None):
        self.path = path

    def recommend(self, data: MatchInput):
        best = max(data.candidates, key=lambda c: c.number == "INV-101", default=None)
        if best is None:
            return {"candidates": [], "model_version": self.model_version, "no_match": True}
        amount = min(best.outstanding_paise, data.transaction.amount_paise)
        return {"candidates": [{"invoice_ids": [str(best.id)], "score": 0.42,
                                "factors": {"fake_feature": 1},
                                "allocations": [{"invoice_id": str(best.id),
                                                 "amount_paise": amount}]}],
                "model_version": self.model_version, "scores_calibrated": True}


class _UnknownInvoiceMatcher(_GoodMatcher):
    def recommend(self, data):
        return {"candidates": [{"invoice_ids": [str(uuid4())], "score": 0.9, "factors": {}}],
                "model_version": self.model_version}


class _OverAllocatingMatcher(_GoodMatcher):
    def recommend(self, data):
        c = data.candidates[0]
        return {"candidates": [{"invoice_ids": [str(c.id)], "score": 0.9, "factors": {},
                                "allocations": [{"invoice_id": str(c.id),
                                                 "amount_paise": c.outstanding_paise + 1}]}],
                "model_version": self.model_version}


class _RaisingMatcher(_GoodMatcher):
    def recommend(self, data):
        raise RuntimeError("model crashed")


class _AutoWriteMatcher(_GoodMatcher):
    def recommend(self, data):
        return {"candidates": [], "model_version": "x", "requires_manual_review": False,
                "no_match": True}


def good_matcher(path=None):
    return _GoodMatcher(path)


def unknown_invoice_matcher(path=None):
    return _UnknownInvoiceMatcher(path)


def over_allocating_matcher(path=None):
    return _OverAllocatingMatcher(path)


def raising_matcher(path=None):
    return _RaisingMatcher(path)


def auto_write_matcher(path=None):
    return _AutoWriteMatcher(path)


def missing_dependency(path=None):
    raise ImportError("No module named 'xgboost'")


class _Extractor:
    name = "fake-ocr"
    version = "0.0-test"

    def extract(self, content, content_type, document_type):
        return {"fields": {"number": "SUP-77", "total_paise": 11800},
                "confidence": {"number": 0.5}}


def extractor():
    return _Extractor()


class _Detector:
    version = "fake-dup-0.0"

    def __init__(self):
        self.calls = 0

    def detect(self, target, others):
        return [{"invoice_id": str(o.id), "score": 0.99, "factors": {"fake": True}}
                for o in others if o.number == target.number.replace("-DUP", "")]


def detector():
    return _Detector()
