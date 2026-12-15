"""Adapter for the ML teammate's trained reconciliation model (XGBoost).

Contract for the teammate's package (configured by RECONCILIATION_MODEL_ENTRYPOINT,
e.g. "cashbridge_ml.reconciliation:build_matcher", and RECONCILIATION_MODEL_PATH):

    def build_matcher(model_path: str) -> Matcher

The returned object exposes `recommend(MatchInput) -> MatchResult | dict` and may expose
`model_version: str`. It must apply its own preprocessing and feature definitions to the
pure-data `MatchInput`; the backend does not re-implement or guess them.

The backend:
- passes only open invoices of the transaction's own organization as candidates;
- validates the output schema and rejects any invoice identifier that was not offered or any
  allocation above the payment amount or an invoice's outstanding balance;
- never lets the model write financial records (results are stored as recommendations);
- falls back to the rule-based engine, and records why, when the model is not configured,
  fails to load, raises, times out or returns invalid output. It never fabricates scores.
"""

import concurrent.futures
import logging
from dataclasses import dataclass

from pydantic import ValidationError

from app.core.config import get_settings
from app.integrations import teammate
from app.integrations.matching import MatchInput, MatchResult
from app.integrations.rule_matcher import RuleBasedMatcher

logger = logging.getLogger(__name__)
MODEL_TIMEOUT_SECONDS = 10.0
_executor = concurrent.futures.ThreadPoolExecutor(max_workers=2,
                                                  thread_name_prefix="ml-matcher")


class InvalidModelOutput(ValueError):
    pass


@dataclass
class EngineResult:
    result: MatchResult
    engine: str  # "ml" or "rule_based"
    fallback_reason: str | None
    scores_calibrated: bool


def model_status() -> dict:
    settings = get_settings()
    loaded = teammate.load(settings.reconciliation_model_entrypoint,
                           artifact_path=settings.reconciliation_model_path)
    return {"configured": bool(settings.reconciliation_model_entrypoint),
            "available": loaded.available,
            "reason": loaded.error,
            "model_version": getattr(loaded.component, "model_version", None)
            if loaded.available else None,
            "calibration_verified": settings.reconciliation_model_calibrated,
            "fallback_engine": RuleBasedMatcher.model_version}


def validate_output(raw, data: MatchInput) -> MatchResult:
    try:
        result = raw if isinstance(raw, MatchResult) else MatchResult.model_validate(raw)
    except ValidationError as exc:
        raise InvalidModelOutput(f"schema: {exc.error_count()} error(s)") from exc
    offered = {c.id: c for c in data.candidates}
    amount = data.transaction.amount_paise
    for candidate in result.candidates:
        unknown = [i for i in candidate.invoice_ids if i not in offered]
        if unknown:
            raise InvalidModelOutput("candidate invoice was not offered to the model")
        if len({offered[i].customer_id for i in candidate.invoice_ids}) > 1:
            raise InvalidModelOutput("candidate set spans several customers")
        if candidate.allocations:
            if sum(a.amount_paise for a in candidate.allocations) > amount:
                raise InvalidModelOutput("allocations exceed the transaction amount")
            if any(a.amount_paise > offered[a.invoice_id].outstanding_paise
                   for a in candidate.allocations):
                raise InvalidModelOutput("allocation exceeds an invoice balance")
    return result


def recommend(data: MatchInput) -> EngineResult:
    settings = get_settings()
    rules = RuleBasedMatcher(max_candidates=settings.reconciliation_max_candidates,
                             date_window_days=settings.reconciliation_date_window_days)
    loaded = teammate.load(settings.reconciliation_model_entrypoint,
                           artifact_path=settings.reconciliation_model_path)
    reason = loaded.error
    if loaded.available:
        try:
            future = _executor.submit(loaded.component.recommend, data.model_copy(deep=True))
            result = validate_output(future.result(timeout=MODEL_TIMEOUT_SECONDS), data)
            calibrated = bool(result.scores_calibrated and settings.reconciliation_model_calibrated)
            result.candidates = result.candidates[: settings.reconciliation_max_candidates]
            return EngineResult(result, "ml", None, calibrated)
        except concurrent.futures.TimeoutError:
            reason = "model_timeout"
        except InvalidModelOutput as exc:
            reason = f"invalid_model_output: {exc}"
        except Exception as exc:  # noqa: BLE001 - model errors must not break reconciliation
            reason = f"model_error: {type(exc).__name__}"
        logger.warning("Reconciliation model fallback", extra={"error_category": "ml_fallback"})
    return EngineResult(rules.recommend(data), "rule_based", reason, False)
