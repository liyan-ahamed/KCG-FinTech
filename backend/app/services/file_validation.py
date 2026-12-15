"""Content-based validation for uploaded financial documents.

The declared Content-Type and the file extension are never trusted on their own: the format is
detected from the bytes, images are fully decoded with Pillow and PDFs are checked for a valid
header and end-of-file marker. Supported: PNG, JPEG (.jpg/.jpeg), WebP and PDF, up to 5 MB.
"""

import io
import os
import re
from dataclasses import dataclass

from PIL import Image, UnidentifiedImageError

from app.models.business import MAX_DOCUMENT_BYTES
from app.services.common import DomainError

# MIME type -> (Pillow format, allowed extensions)
SUPPORTED_TYPES: dict[str, tuple[str | None, tuple[str, ...]]] = {
    "image/png": ("PNG", ("png",)),
    "image/jpeg": ("JPEG", ("jpg", "jpeg")),
    "image/webp": ("WEBP", ("webp",)),
    "application/pdf": (None, ("pdf",)),
}
# Decoding cap: a small compressed file can expand to a huge bitmap (decompression bomb).
MAX_IMAGE_PIXELS = 40_000_000
_GENERIC_DECLARED = {"", "application/octet-stream", "binary/octet-stream"}
_PDF_HEADER = re.compile(rb"^%PDF-[12]\.\d")


class UnsupportedDocument(DomainError):
    status_code = 415


class DocumentTooLarge(DomainError):
    status_code = 413


class InvalidDocument(DomainError):
    status_code = 422


@dataclass(frozen=True)
class ValidatedDocument:
    content_type: str
    filename: str
    size_bytes: int


def safe_filename(filename: str | None) -> str:
    name = os.path.basename((filename or "").replace("\\", "/")).strip()
    name = re.sub(r"[^A-Za-z0-9._ -]", "_", name)[:200].strip(" .")
    return name or "document"


def detect_content_type(content: bytes) -> str | None:
    if content.startswith(b"\x89PNG\r\n\x1a\n"):
        return "image/png"
    if content.startswith(b"\xff\xd8\xff"):
        return "image/jpeg"
    if len(content) >= 12 and content[:4] == b"RIFF" and content[8:12] == b"WEBP":
        return "image/webp"
    if _PDF_HEADER.match(content):
        return "application/pdf"
    return None


def _check_image(content: bytes, expected_format: str) -> None:
    try:
        with Image.open(io.BytesIO(content)) as image:
            if image.format != expected_format:
                raise InvalidDocument("Image content does not match its format")
            width, height = image.size
            if width < 1 or height < 1 or width * height > MAX_IMAGE_PIXELS:
                raise InvalidDocument("Image dimensions are not supported")
            image.verify()
        with Image.open(io.BytesIO(content)) as image:
            image.load()  # full decode: catches truncated or corrupt pixel data
    except InvalidDocument:
        raise
    except (UnidentifiedImageError, OSError, SyntaxError, ValueError,
            Image.DecompressionBombError) as exc:
        raise InvalidDocument("Image file is corrupt or unreadable") from exc


def _check_pdf(content: bytes) -> None:
    if b"%%EOF" not in content[-2048:]:
        raise InvalidDocument("PDF file is truncated or malformed")


def validate_document(filename: str | None, declared_type: str | None, content: bytes,
                      max_bytes: int = MAX_DOCUMENT_BYTES) -> ValidatedDocument:
    limit = min(max_bytes, MAX_DOCUMENT_BYTES)
    if not content:
        raise InvalidDocument("Uploaded file is empty")
    if len(content) > limit:
        raise DocumentTooLarge(f"Uploaded file exceeds the maximum size of {limit} bytes")
    name = safe_filename(filename)
    detected = detect_content_type(content)
    if detected is None:
        raise UnsupportedDocument("Unsupported file type; upload PNG, JPG, JPEG, WebP or PDF")
    pillow_format, extensions = SUPPORTED_TYPES[detected]
    extension = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if extension not in extensions:
        raise UnsupportedDocument("File extension does not match the file contents")
    declared = (declared_type or "").split(";")[0].strip().lower()
    declared = {"image/jpg": "image/jpeg", "image/pjpeg": "image/jpeg"}.get(declared, declared)
    if declared not in _GENERIC_DECLARED and declared != detected:
        raise UnsupportedDocument("Declared content type does not match the file contents")
    if pillow_format:
        _check_image(content, pillow_format)
    else:
        _check_pdf(content)
    return ValidatedDocument(content_type=detected, filename=name, size_bytes=len(content))
