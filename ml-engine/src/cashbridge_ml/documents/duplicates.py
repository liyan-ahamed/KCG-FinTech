"""Tenant-scoped exact and near-duplicate invoice screening."""
import hashlib
import re
from dataclasses import dataclass

from rapidfuzz import fuzz
from sklearn.feature_extraction.text import TfidfVectorizer

from .extract import ExtractedDocument


def normalized(value):
    return re.sub(r"[^a-z0-9]", "", (value or "").casefold())


@dataclass(frozen=True)
class DocumentRecord:
    document_id: str
    business_id: str
    document_type: str
    document: ExtractedDocument
    sha256: str
    paid_paise: int = 0
    supplier_identifier: str | None = None
    customer_identifier: str | None = None

    @classmethod
    def from_bytes(cls, document_id, business_id, document_type, document, payload,
                   paid_paise=0, supplier_identifier=None, customer_identifier=None):
        return cls(document_id, business_id, document_type, document,
                   hashlib.sha256(payload).hexdigest(), paid_paise,
                   supplier_identifier, customer_identifier)


def find_duplicates(new: DocumentRecord, existing: list[DocumentRecord]) -> dict:
    peers = [item for item in existing if item.business_id == new.business_id
             and item.document_type == new.document_type and item.document_id != new.document_id]
    names = [(item.document.supplier_name or "") + " " + (item.document.customer_name or "")
             for item in [new, *peers]]
    tfidf = TfidfVectorizer(analyzer="char_wb", ngram_range=(2, 4))
    vectors = tfidf.fit_transform(names) if any(name.strip() for name in names) else None
    matches = []
    for position, item in enumerate(peers, 1):
        reasons = []
        exact_hash = new.sha256 == item.sha256
        reference = bool(normalized(new.document.invoice_number) and
                         normalized(new.document.invoice_number) == normalized(item.document.invoice_number))
        gstin = bool(new.document.gstin and new.document.gstin == item.document.gstin)
        party_ids = bool((new.supplier_identifier and item.supplier_identifier and
                          new.supplier_identifier == item.supplier_identifier) or
                         (new.customer_identifier and item.customer_identifier and
                          new.customer_identifier == item.customer_identifier))
        amount = (new.document.total_invoice_amount_paise is not None and
                  new.document.total_invoice_amount_paise == item.document.total_invoice_amount_paise)
        day = bool(new.document.invoice_date and new.document.invoice_date == item.document.invoice_date)
        name_score = fuzz.ratio(names[0].casefold(), names[position].casefold()) / 100
        cosine = float((vectors[0] @ vectors[position].T).toarray()[0, 0]) if vectors is not None else 0.0
        if exact_hash:
            reasons.append("Identical document SHA-256")
        if reference:
            reasons.append("Same normalized invoice number")
        if gstin:
            reasons.append("Same GSTIN")
        if party_ids:
            reasons.append("Same party identifier")
        if amount:
            reasons.append("Same invoice amount")
        if day:
            reasons.append("Same invoice date")
        if name_score >= .8:
            reasons.append("Similar party names")
        score = (1.0 if exact_hash else .3 * reference + .15 * gstin + .15 * party_ids + .2 * amount +
                 .1 * day + .15 * name_score + .1 * cosine)
        if exact_hash or (reference and (amount or name_score >= .8)) or score >= .7:
            matches.append(dict(document_id=item.document_id, similarity_score=round(score, 4),
                                exact_document_hash=exact_hash,
                                reasons=reasons, potential_duplicate_payment_exposure_paise=item.paid_paise))
    matches.sort(key=lambda item: -item["similarity_score"])
    return dict(duplicate_status="exact duplicate" if matches and matches[0]["exact_document_hash"]
                else "possible duplicate" if matches else "no duplicate found",
                potential_matches=matches, manual_review_required=bool(matches))
