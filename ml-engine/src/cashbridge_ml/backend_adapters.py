"""Factories that plug this package into the CashBridge backend's integration contracts.

The backend loads components from server settings only (``package.module:factory``):

    RECONCILIATION_MODEL_ENTRYPOINT=cashbridge_ml.backend_adapters:build_matcher
    RECONCILIATION_MODEL_PATH=<ml-engine>/models/supervised        (optional)
    DUPLICATE_DETECTOR_ENTRYPOINT=cashbridge_ml.backend_adapters:build_duplicate_detector
    DOCUMENT_EXTRACTOR_ENTRYPOINT=cashbridge_ml.backend_adapters:build_document_extractor

Contracts (see backend/app/integrations/{ml_matching,duplicates,ocr}.py):

* ``build_matcher(model_path) -> obj.recommend(MatchInput) -> MatchResult-shaped dict``
* ``build_duplicate_detector() -> obj.detect(target, others) -> [{invoice_id, score, factors}]``
* ``build_document_extractor() -> obj.extract(bytes, content_type, document_type)
  -> {"fields": {...}, "confidence": {...}}``

The adapters accept the backend's Pydantic objects or plain dicts (duck typed), so this package
never imports backend code. Every result is a recommendation: ``requires_manual_review`` is
always true and nothing here writes financial records. Scores are XGBoost ranking scores and
are reported as *not* calibrated.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
from datetime import date, datetime
from itertools import combinations
from pathlib import Path
from typing import Any

import joblib
import pandas as pd

from cashbridge_ml.documents.duplicates import DocumentRecord, find_duplicates
from cashbridge_ml.documents.extract import (MAX_DOCUMENT_BYTES, ExtractedDocument,
                                             PaddleAdapter, extract_document)
from cashbridge_ml.reconciliation.candidates import Invoice
from cashbridge_ml.reconciliation.features import (FEATURE_COLUMNS, MISSING, History,
                                                   NameCorpus, clean, description_parts,
                                                   name_score, pair_features)
from cashbridge_ml.reconciliation.rules import decide, value

PACKAGE_VERSION = "0.1.0"
MAX_CANDIDATES = 5
MAX_BUNDLE = 3


def default_model_dir() -> Path:
    """Model directory: env override, else the repository's ``models/supervised``."""
    override = os.environ.get("CASHBRIDGE_ML_MODEL_DIR")
    if override:
        return Path(override)
    return Path(__file__).resolve().parents[2] / "models" / "supervised"


def _plain(data: Any) -> dict:
    if hasattr(data, "model_dump"):
        return data.model_dump(mode="python")
    if isinstance(data, dict):
        return data
    raise TypeError("Expected a Pydantic model or a mapping")


def _alnum(text: Any) -> str:
    return re.sub(r"[^a-z0-9]", "", str(text or "").casefold())


def _day(value: Any) -> int | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.date().toordinal()
    if isinstance(value, date):
        return value.toordinal()
    return date.fromisoformat(str(value)[:10]).toordinal()


# Reconciliation --------------------------------------------------------------------------

class BackendMatcher:
    """Scores the backend's tenant-scoped candidate invoices with the trained XGBoost model.

    Features are produced by the same ``pair_features`` code used in training. Clues the
    backend cannot supply (for example a verified invoice-age history) are passed as missing
    values, which XGBoost handles natively, rather than guessed.
    """

    def __init__(self, model_dir: Path, model=None):
        self.model_dir = Path(model_dir)
        schema = json.loads((self.model_dir / "feature_schema.json").read_text())
        if schema != list(FEATURE_COLUMNS):
            raise ValueError("Saved model feature schema differs from current feature code")
        selected = json.loads((self.model_dir / "configuration.json").read_text())["selected"]
        report = json.loads((self.model_dir / "metrics.json").read_text())[selected]
        self.threshold = float(report["threshold"])
        self.review_threshold = float(report["review_threshold"])
        self.model = model if model is not None else joblib.load(self.model_dir / "xgboost.joblib")
        self.model_version = f"cashbridge-ml-{selected}-{PACKAGE_VERSION}"

    # -- feature construction ----------------------------------------------------------------
    def _rows(self, data: dict) -> tuple[list[dict], dict[str, dict]]:
        tx = data["transaction"]
        customers = {str(c["id"]): c for c in data.get("customers", [])}
        candidates = {str(c["id"]): c for c in data.get("candidates", [])}
        day = _day(tx["booked_at"])
        payment = int(tx["amount_paise"])
        description = " ".join(filter(None, [tx.get("description"), tx.get("reference")]))
        payer_from_text, regex_refs = description_parts(description)
        payer = clean(tx.get("payer_name")) or payer_from_text
        haystack = _alnum(f"{description} {tx.get('external_id') or ''}")
        numbers = {key: _alnum(c["number"]) for key, c in candidates.items()}
        found = tuple(sorted({n for n in numbers.values() if len(n) >= 3 and n in haystack}))
        references = found or tuple(_alnum(r) for r in regex_refs)
        payer_id = _alnum(tx.get("account_identifier"))

        names = {key: clean(c.get("name")) for key, c in customers.items()}
        corpus = NameCorpus(names.values())
        cosines = corpus.similarities(payer)
        history: dict[str, History] = {}
        for item in data.get("history", []):
            stats = history.setdefault(str(item["customer_id"]), History())
            stats.lines += 1
            stats.total_cash += int(item["amount_paise"])

        rows = []
        for key, cand in candidates.items():
            customer_key = str(cand["customer_id"])
            name = names.get(customer_key, "")
            issued = _day(cand.get("issue_date")) or _day(cand.get("due_date")) or day
            invoice = Invoice(key=key, customer=customer_key, name=name,
                              payer_id=_alnum((customers.get(customer_key) or {})
                                              .get("external_ref")),
                              reference=numbers[key], issued=issued,
                              due=_day(cand.get("due_date")),
                              balance=int(cand["outstanding_paise"]))
            stats = history.get(customer_key, History())
            features = pair_features(invoice, day, payment, payer_id, references,
                                     name_score(payer, name), cosines.get(name, MISSING), stats)
            # The backend history carries no issue-to-payment age; leave the clue missing.
            features["mean_verified_invoice_age_days"] = MISSING
            rows.append(dict(invoice_id=key, customer_id=customer_key, **features))
        return rows, candidates

    # -- contract ----------------------------------------------------------------------------
    def recommend(self, input_data) -> dict:
        data = _plain(input_data)
        payment = int(data["transaction"]["amount_paise"])
        rows, candidates = self._rows(data)
        base = dict(model_version=self.model_version, requires_manual_review=True,
                    scores_calibrated=False)
        if not rows:
            return {**base, "candidates": [], "no_match": True}
        scores = self.model.predict_proba(pd.DataFrame(rows)[list(FEATURE_COLUMNS)])[:, 1]
        for row, score in zip(rows, scores, strict=True):
            row["model_score"] = float(score)
        rule = decide(rows)
        rule_ids = {r["invoice_id"] for r in rule.ranked[:1]} if rule.status == "exact match" \
            else set()

        results = []
        for row in sorted(rows, key=lambda r: (-r["model_score"], r["invoice_id"])):
            if row["model_score"] < self.review_threshold and row["invoice_id"] not in rule_ids:
                continue
            outstanding = int(candidates[row["invoice_id"]]["outstanding_paise"])
            amount = min(payment, outstanding)
            results.append(dict(
                invoice_ids=[row["invoice_id"]], score=round(row["model_score"], 6),
                factors=self._factors(row, rule.status if row["invoice_id"] in rule_ids
                                      else None),
                allocations=[dict(invoice_id=row["invoice_id"], amount_paise=amount)]))

        # Same-customer bundles whose open balances add up exactly to the payment.
        ranked = sorted(rows, key=lambda r: -r["model_score"])[:12]
        for size in range(2, MAX_BUNDLE + 1):
            for group in combinations(ranked, size):
                if len({r["customer_id"] for r in group}) != 1:
                    continue
                balances = [int(candidates[r["invoice_id"]]["outstanding_paise"]) for r in group]
                if sum(balances) != payment:
                    continue
                score = sum(r["model_score"] for r in group) / size
                results.append(dict(
                    invoice_ids=[r["invoice_id"] for r in group], score=round(score, 6),
                    factors={"bundle": "Combined open balances equal the payment",
                             "invoice_count": size},
                    allocations=[dict(invoice_id=r["invoice_id"], amount_paise=b)
                                 for r, b in zip(group, balances, strict=True)]))
        results.sort(key=lambda c: -c["score"])
        results = results[:MAX_CANDIDATES]
        return {**base, "candidates": results, "no_match": not results}

    def _factors(self, row: dict, rule_status: str | None) -> dict:
        factors: dict[str, str | int | float | bool] = {}
        if rule_status:
            factors["rule"] = rule_status
        if value(row, "exact_reference") == 1:
            factors["reference"] = "Invoice number found in the bank narration"
        if value(row, "known_payer_match") == 1:
            factors["payer"] = "Known payer account"
        if value(row, "exact_amount") == 1:
            factors["amount"] = "Exact outstanding amount"
        elif 0 < value(row, "payment_balance_ratio", -1) < 1:
            factors["amount"] = "Possible partial payment"
        similarity = value(row, "name_similarity", -1)
        if similarity >= 0:
            factors["name_similarity"] = round(similarity, 3)
        days = value(row, "days_from_due", float("nan"))
        if days == days:  # not NaN
            factors["days_from_due"] = int(days)
        factors["model_score"] = round(row["model_score"], 4)
        factors["meets_suggestion_cutoff"] = row["model_score"] >= self.threshold
        return factors


def build_matcher(model_path: str | None = None) -> BackendMatcher:
    return BackendMatcher(Path(model_path) if model_path else default_model_dir())


# Duplicate detection ---------------------------------------------------------------------

class BackendDuplicateDetector:
    version = f"cashbridge-ml-duplicates-{PACKAGE_VERSION}"

    @staticmethod
    def _record(doc: dict) -> DocumentRecord:
        identifier = str(doc.get("id") or "new")
        party = str(doc["counterparty_id"]) if doc.get("counterparty_id") else None
        extracted = ExtractedDocument(
            document_type="invoice", extraction_method="provided_text",
            invoice_number=doc.get("number"), invoice_date=doc.get("issue_date"),
            supplier_name=doc.get("counterparty_name"),
            total_invoice_amount_paise=doc.get("total_paise"), raw_text=doc.get("text") or "")
        # The backend supplies records, not file bytes: use a per-record digest so that
        # identical-hash evidence is never claimed for two different records.
        digest = hashlib.sha256(f"record:{identifier}".encode()).hexdigest()
        return DocumentRecord(document_id=identifier, business_id="tenant",
                              document_type="invoice", document=extracted, sha256=digest,
                              supplier_identifier=party)

    def detect(self, target, others) -> list[dict]:
        new = self._record(_plain(target))
        existing = [self._record(_plain(o)) for o in others if _plain(o).get("id")]
        result = find_duplicates(new, existing)
        return [dict(invoice_id=m["document_id"], score=min(1.0, max(0.0, m["similarity_score"])),
                     factors={"reasons": "; ".join(m["reasons"]) or "Similar record",
                              "engine": "tfidf+rapidfuzz"})
                for m in result["potential_matches"]]


def build_duplicate_detector() -> BackendDuplicateDetector:
    return BackendDuplicateDetector()


# Document extraction ---------------------------------------------------------------------

ML_DOCUMENT_TYPES = {"invoice", "purchase_order", "delivery_receipt", "credit_note"}


class BackendDocumentExtractor:
    name = "cashbridge-ml-extractor"
    version = PACKAGE_VERSION

    def __init__(self):
        self._ocr = PaddleAdapter()  # loads lazily, only for scanned documents

    def extract(self, content: bytes, content_type: str, document_type: str) -> dict:
        if len(content) > MAX_DOCUMENT_BYTES:
            raise ValueError("Document exceeds the extractor size limit")
        kind = document_type if document_type in ML_DOCUMENT_TYPES else "unknown"
        media = "image/jpeg" if content_type == "image/jpg" else content_type
        document = extract_document(content, media, kind, self._ocr)
        fields = document.model_dump(mode="json", exclude={"field_confidence"})
        confidence = {k: v for k, v in document.field_confidence.items() if v is not None}
        return {"fields": fields, "confidence": confidence}


def build_document_extractor() -> BackendDocumentExtractor:
    return BackendDocumentExtractor()


__all__ = ["build_matcher", "build_duplicate_detector", "build_document_extractor",
           "BackendMatcher", "BackendDuplicateDetector", "BackendDocumentExtractor"]
