"""Read document text, then conservatively extract financial fields."""
from __future__ import annotations

import re
import os
from datetime import date
from decimal import Decimal, InvalidOperation
from io import BytesIO
from pathlib import Path
from PIL import Image, UnidentifiedImageError
from typing import Literal

from pydantic import BaseModel, Field

MAX_DOCUMENT_BYTES = 10 * 1024 * 1024
SUPPORTED = {"application/pdf", "image/png", "image/jpeg"}


class ExtractedLine(BaseModel):
    description: str
    quantity: Decimal | None = None
    unit_price_paise: int | None = None


class ExtractedDocument(BaseModel):
    document_type: Literal["invoice", "purchase_order", "delivery_receipt", "credit_note", "unknown"]
    extraction_method: Literal["embedded_text", "paddleocr", "provided_text"]
    invoice_number: str | None = None
    invoice_date: date | None = None
    due_date: date | None = None
    supplier_name: str | None = None
    customer_name: str | None = None
    gstin: str | None = None
    purchase_order_reference: str | None = None
    product_lines: list[ExtractedLine] = Field(default_factory=list)
    subtotal_paise: int | None = None
    cgst_paise: int | None = None
    sgst_paise: int | None = None
    igst_paise: int | None = None
    total_tax_paise: int | None = None
    total_invoice_amount_paise: int | None = None
    field_confidence: dict[str, float | None] = Field(default_factory=dict)
    issues: list[str] = Field(default_factory=list)
    raw_text: str = ""


class PaddleAdapter:
    """Load pretrained PaddleOCR once, on first scanned document."""

    def __init__(self):
        self._model = None

    def recognize(self, payload: bytes, media_type: str) -> tuple[str, dict[str, float]]:
        if self._model is None:
            os.environ.setdefault("PADDLE_PDX_CACHE_HOME", str(Path(__file__).resolve().parents[3] / ".cache/paddlex"))
            try:
                from paddleocr import PaddleOCR
            except ImportError as exc:
                raise RuntimeError("PaddleOCR is unavailable; install the optional OCR dependencies") from exc
            self._model = PaddleOCR(use_doc_orientation_classify=False,
                                    use_doc_unwarping=False, use_textline_orientation=False,
                                    device="cpu")
        suffix = {"application/pdf": ".pdf", "image/png": ".png", "image/jpeg": ".jpg"}[media_type]
        from tempfile import NamedTemporaryFile
        with NamedTemporaryFile(suffix=suffix) as temporary:
            temporary.write(payload)
            temporary.flush()
            pages = self._model.predict(input=temporary.name)
        lines, scores = [], []
        for page in pages:
            result = page.json.get("res", page.json)
            lines.extend(result.get("rec_texts", []))
            scores.extend(float(score) for score in result.get("rec_scores", []))
        return "\n".join(lines), dict(zip(lines, scores))


def to_paise(raw: str) -> int | None:
    try:
        amount = Decimal(raw.replace(",", "").replace("₹", "").strip())
    except InvalidOperation:
        return None
    if not amount.is_finite() or amount < 0 or amount.as_tuple().exponent < -2:
        return None
    return int(amount * 100)


def labelled(text: str, labels: str) -> str | None:
    match = re.search(rf"(?im)^\s*(?:{labels})\s*[:#-]\s*(.+?)\s*$", text)
    return match.group(1).strip() if match else None


def parsed_date(value: str | None) -> date | None:
    if not value:
        return None
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        return None


def parse_text(text: str, document_type="invoice", method="provided_text",
               recognition_confidence: dict[str, float] | None = None) -> ExtractedDocument:
    labels = {
        "invoice_number": r"invoice\s*(?:number|no\.?|#)",
        "invoice_date": r"invoice\s*date|date",
        "due_date": r"due\s*date",
        "supplier_name": r"supplier|seller|vendor",
        "customer_name": r"customer|buyer|bill\s*to",
        "gstin": r"gstin|gst\s*(?:number|no\.?|#)",
        "purchase_order_reference": r"(?:purchase\s*order|po)\s*(?:reference|number|no\.?)",
        "subtotal_paise": r"subtotal|taxable\s*value",
        "cgst_paise": r"cgst", "sgst_paise": r"sgst", "igst_paise": r"igst",
        "total_tax_paise": r"total\s*tax",
        "total_invoice_amount_paise": r"grand\s*total|invoice\s*total|total\s*amount",
    }
    sources = {key: labelled(text, expression) for key, expression in labels.items()}
    fields = sources.copy()
    for key in ("invoice_date", "due_date"):
        fields[key] = parsed_date(sources[key])
    for key in fields:
        if key.endswith("_paise"):
            fields[key] = to_paise(sources[key]) if sources[key] else None
    if fields["gstin"] and not re.fullmatch(r"[0-9]{2}[A-Z0-9]{13}", fields["gstin"], re.I):
        fields["gstin"] = None
    lines = []
    for description, quantity, unit in re.findall(
        r"(?im)^\s*(?:item|product)\s*[:#-]\s*(.+?)\s*\|\s*qty\s*[:=]\s*([\d.]+)\s*\|\s*unit\s*[:=]\s*([\d,.]+)\s*$", text):
        lines.append(ExtractedLine(description=description.strip(), quantity=Decimal(quantity),
                                   unit_price_paise=to_paise(unit)))
    issues = []
    required = ("invoice_number", "invoice_date", "supplier_name", "customer_name",
                "total_invoice_amount_paise") if document_type == "invoice" else ()
    issues.extend(f"Missing or unreadable {key}" for key in required if fields[key] is None)
    if fields["due_date"] and fields["invoice_date"] and fields["due_date"] < fields["invoice_date"]:
        issues.append("Due date precedes invoice date")
    taxes = [fields[key] for key in ("cgst_paise", "sgst_paise", "igst_paise")]
    known_tax = sum(item for item in taxes if item is not None)
    if fields["total_tax_paise"] is not None and any(item is not None for item in taxes):
        if known_tax != fields["total_tax_paise"]:
            issues.append("Tax components do not sum to total tax")
    subtotal, total = fields["subtotal_paise"], fields["total_invoice_amount_paise"]
    if subtotal is not None and total is not None and (fields["total_tax_paise"] is not None or any(
            item is not None for item in taxes)):
        tax = fields["total_tax_paise"] if fields["total_tax_paise"] is not None else known_tax
        if subtotal + tax != total:
            issues.append("Subtotal and tax do not equal invoice total")
    confidence = {}
    for key, extracted in fields.items():
        source = sources[key]
        if extracted is None or source is None or recognition_confidence is None:
            confidence[key] = None
            continue
        confidence[key] = next((score for line, score in recognition_confidence.items()
                                if source.casefold() in line.casefold()), None)
    return ExtractedDocument(document_type=document_type, extraction_method=method,
                             product_lines=lines, field_confidence=confidence, issues=issues,
                             raw_text=text, **fields)


def extract_document(payload: bytes, media_type: str, document_type="invoice",
                     ocr: PaddleAdapter | None = None) -> ExtractedDocument:
    if media_type not in SUPPORTED or not payload or len(payload) > MAX_DOCUMENT_BYTES:
        raise ValueError("Unsupported, empty, or oversized document")
    if media_type.startswith("image/"):
        try:
            with Image.open(BytesIO(payload)) as image:
                if image.width * image.height > 25_000_000:
                    raise ValueError("Image exceeds 25 million pixels")
                image.verify()
        except UnidentifiedImageError as exc:
            raise ValueError("Unreadable image") from exc
    if media_type == "application/pdf":
        from pypdf import PdfReader
        reader = PdfReader(BytesIO(payload))
        if len(reader.pages) > 10:
            raise ValueError("PDF exceeds ten pages")
        embedded = "\n".join(page.extract_text() or "" for page in reader.pages)
        if embedded.strip():
            return parse_text(embedded, document_type, "embedded_text")
    text, confidence = (ocr or PaddleAdapter()).recognize(payload, media_type)
    return parse_text(text, document_type, "paddleocr", confidence)
