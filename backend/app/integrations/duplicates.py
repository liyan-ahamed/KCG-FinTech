"""Duplicate invoice detection: teammate algorithm (TF-IDF + cosine + RapidFuzz) when
configured, otherwise a deterministic baseline. Warnings only; nothing is merged or deleted.

Teammate contract (DUPLICATE_DETECTOR_ENTRYPOINT="package.module:factory"):

    factory() -> object with
        version: str
        detect(target: InvoiceDocument, others: list[InvoiceDocument]) -> list[dict]
    each dict: {"invoice_id": UUID|str, "score": float in [0, 1], "factors": {...}}

The backend validates every returned id against the candidates it supplied.
"""

from datetime import date
from uuid import UUID

from pydantic import BaseModel, Field, ValidationError

from app.core.config import get_settings
from app.integrations import similarity as sim
from app.integrations import teammate

BASELINE_VERSION = "duplicate-baseline-v1"
WARNING_THRESHOLD = 0.6


class InvoiceDocument(BaseModel):
    id: UUID | None = None
    number: str
    counterparty_id: UUID | None = None
    counterparty_name: str | None = None
    total_paise: int
    issue_date: date | None = None
    text: str = ""  # line descriptions, notes and extracted document text


class DuplicateWarning(BaseModel):
    invoice_id: UUID
    score: float = Field(ge=0, le=1)
    factors: dict[str, str | int | float | bool]


class DetectionResult(BaseModel):
    warnings: list[DuplicateWarning]
    engine: str
    version: str
    fallback_reason: str | None = None


def _jaccard(a: str, b: str) -> float:
    ta, tb = set(sim.tokens(a)), set(sim.tokens(b))
    if not ta or not tb:
        return 0.0
    return len(ta & tb) / len(ta | tb)


def baseline(target: InvoiceDocument, others: list[InvoiceDocument]) -> list[DuplicateWarning]:
    found = []
    target_number = sim.alnum(target.number)
    for other in others:
        number_score = sim.ratio(target_number, sim.alnum(other.number))
        same_party = bool(target.counterparty_id and target.counterparty_id
                          == other.counterparty_id)
        party_score = 1.0 if same_party else sim.name_similarity(
            target.counterparty_name or "", other.counterparty_name or "")
        amount_equal = target.total_paise == other.total_paise
        amount_close = (abs(target.total_paise - other.total_paise)
                        <= max(target.total_paise, other.total_paise) * 0.01)
        days = (abs((target.issue_date - other.issue_date).days)
                if target.issue_date and other.issue_date else None)
        text_score = _jaccard(target.text, other.text)
        score = (0.35 * number_score + 0.2 * party_score
                 + 0.25 * (1.0 if amount_equal else 0.5 if amount_close else 0.0)
                 + 0.1 * (1.0 if days is not None and days <= 7 else 0.0)
                 + 0.1 * text_score)
        if score >= WARNING_THRESHOLD and (number_score >= 0.8 or amount_equal):
            found.append(DuplicateWarning(invoice_id=other.id, score=round(score, 3), factors={
                "invoice_number_similarity": round(number_score, 3),
                "same_counterparty": same_party,
                "counterparty_similarity": round(party_score, 3),
                "amount_equal": amount_equal, "amount_within_1pct": amount_close,
                "days_apart": days if days is not None else -1,
                "text_token_overlap": round(text_score, 3),
                "similarity_backend": sim.BACKEND}))
    return sorted(found, key=lambda w: -w.score)


def detect(target: InvoiceDocument, others: list[InvoiceDocument]) -> DetectionResult:
    others = [o for o in others if o.id is not None and o.id != target.id]
    loaded = teammate.load(get_settings().duplicate_detector_entrypoint)
    reason = loaded.error
    if loaded.available:
        try:
            raw = loaded.component.detect(target.model_copy(deep=True),
                                          [o.model_copy(deep=True) for o in others])
            warnings = [DuplicateWarning.model_validate(row) for row in raw]
            offered = {o.id for o in others}
            if any(w.invoice_id not in offered for w in warnings):
                raise ValueError("unknown invoice id")
            return DetectionResult(warnings=sorted(warnings, key=lambda w: -w.score),
                                   engine="teammate",
                                   version=str(getattr(loaded.component, "version", "unknown")))
        except (ValidationError, ValueError, TypeError) as exc:
            reason = f"invalid_output: {type(exc).__name__}"
        except Exception as exc:  # noqa: BLE001
            reason = f"detector_error: {type(exc).__name__}"
    return DetectionResult(warnings=baseline(target, others), engine="deterministic_baseline",
                           version=BASELINE_VERSION, fallback_reason=reason)
