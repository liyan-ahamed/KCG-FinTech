"""Financial document extraction (teammate's PaddleOCR / pretrained extractor).

Teammate contract (DOCUMENT_EXTRACTOR_ENTRYPOINT="package.module:factory"):

    factory() -> object with
        name: str              e.g. "paddleocr"
        version: str
        extract(content: bytes, content_type: str, document_type: str) -> dict
            {"fields": {...}, "confidence": {"field": float, ...}}

Output is stored as an unverified extraction, separate from financial records. When no
extractor is configured or it fails, the extraction is marked `ocr_unavailable` / `failed`
with the reason, and the user enters the values manually.
"""

from dataclasses import dataclass

from app.core.config import get_settings
from app.integrations import teammate

MAX_FIELDS = 200


@dataclass
class ExtractionOutput:
    available: bool
    fields: dict | None
    confidence: dict | None
    extractor: str | None
    version: str | None
    error: str | None


def status() -> dict:
    loaded = teammate.load(get_settings().document_extractor_entrypoint)
    return {"configured": bool(get_settings().document_extractor_entrypoint),
            "available": loaded.available, "reason": loaded.error,
            "extractor": getattr(loaded.component, "name", None) if loaded.available else None,
            "version": getattr(loaded.component, "version", None) if loaded.available else None,
            "manual_entry_supported": True}


def _clean(value, depth: int = 0):
    """Keep JSON-safe primitives only; extracted values are data, never instructions."""
    if depth > 4:
        return None
    if isinstance(value, dict):
        return {str(k)[:100]: _clean(v, depth + 1) for k, v in list(value.items())[:MAX_FIELDS]}
    if isinstance(value, list):
        return [_clean(v, depth + 1) for v in value[:MAX_FIELDS]]
    if isinstance(value, str):
        return value[:2000]
    if isinstance(value, (int, float, bool)) or value is None:
        return value
    return str(value)[:200]


def extract(content: bytes, content_type: str, document_type: str) -> ExtractionOutput:
    loaded = teammate.load(get_settings().document_extractor_entrypoint)
    if not loaded.available:
        return ExtractionOutput(False, None, None, None, None, loaded.error)
    name = str(getattr(loaded.component, "name", "teammate_extractor"))[:100]
    version = str(getattr(loaded.component, "version", "unknown"))[:100]
    try:
        raw = loaded.component.extract(content, content_type, document_type)
        if not isinstance(raw, dict) or not isinstance(raw.get("fields"), dict):
            raise TypeError("extractor must return {'fields': {...}}")
        confidence = raw.get("confidence") or {}
        if not isinstance(confidence, dict):
            raise TypeError("confidence must be a mapping")
        return ExtractionOutput(True, _clean(raw["fields"]), _clean(confidence), name, version,
                                None)
    except Exception as exc:  # noqa: BLE001 - extraction failure must not lose the upload
        return ExtractionOutput(True, None, None, name, version,
                                f"extraction_failed: {type(exc).__name__}")
