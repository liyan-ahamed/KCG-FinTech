"""Bank statement CSV import: validation, normalization, classification and idempotency.

Idempotency has two layers:
- File: the same bytes for the same organization return the earlier import (sha256 unique).
- Row: each transaction gets an account-scoped fingerprint. Overlapping statements and
  re-exports therefore never create a second row for the same bank movement. A bank
  reference (UTR) is also unique per account and direction.

Rows are never forced onto invoices. Credits that look like Razorpay settlements or cash
deposits are classified separately so they are never counted as new customer payments.
"""

import csv
import hashlib
import io
import itertools
import re
from dataclasses import dataclass, field
from datetime import date, datetime, time
from decimal import ROUND_HALF_UP, Decimal
from uuid import UUID
from zoneinfo import ZoneInfo

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import BankStatementImport, BankTransaction
from app.services.audit import audit
from app.services.common import BadRequest
from app.services.documents import store_document

STATEMENT_CONTENT_TYPES = {"text/csv", "text/plain", "application/vnd.ms-excel",
                           "application/csv"}
DEFAULT_DATE_FORMATS = ("%d/%m/%Y", "%d-%m-%Y", "%Y-%m-%d", "%d/%m/%y", "%d-%m-%y",
                        "%d %b %Y", "%d-%b-%Y", "%d %b %y", "%d-%b-%y", "%d.%m.%Y")
MAX_REPORTED_ERRORS = 200
MAX_PAISE = 10**15  # far above any real statement line; guards against garbage values

# Header aliases used when no explicit column mapping is supplied.
HEADER_ALIASES = {
    "date": ("txn date", "transaction date", "date", "value date", "posting date",
             "tran date"),
    "description": ("description", "narration", "particulars", "remarks", "details",
                    "transaction remarks", "transaction details"),
    "credit": ("credit", "deposit amt.", "deposit amt", "deposit", "deposits", "cr amount",
               "credit amount", "credit amt"),
    "debit": ("debit", "withdrawal amt.", "withdrawal amt", "withdrawal", "withdrawals",
              "dr amount", "debit amount", "debit amt"),
    "reference": ("utr", "utr no", "utr number", "reference", "ref no", "ref no.",
                  "chq/ref no", "chq./ref.no.", "cheque/ref no", "transaction id",
                  "reference number"),
    "account": ("account", "account number", "account no", "a/c no"),
    "balance": ("balance", "closing balance", "available balance", "running balance"),
}

_GATEWAY = re.compile(r"\b(RAZORPAY|RZP|RAZORPAYX|RAZORPAY SOFTWARE)\b")
_CASH_DEPOSIT = re.compile(r"\b(CASH DEP(OSIT)?|BY CASH|CSH DEP|CASH DEPOSIT|CDM)\b")
_UTR_PATTERNS = (
    re.compile(r"\bUPI[/: -]+(\d{12})\b"),
    re.compile(r"\b(?:NEFT|RTGS|IMPS)[/: -]+([A-Z0-9]{11,22})\b"),
    re.compile(r"\b(\d{12})\b"),
)


class ColumnMapping(BaseModel):
    """Header names in the uploaded CSV. Either credit/debit columns or one signed amount."""
    model_config = ConfigDict(extra="forbid")
    date: str = Field(min_length=1, max_length=100)
    description: str = Field(min_length=1, max_length=100)
    credit: str | None = Field(default=None, max_length=100)
    debit: str | None = Field(default=None, max_length=100)
    amount: str | None = Field(default=None, max_length=100,
                               description="Single signed amount column (credit positive)")
    reference: str | None = Field(default=None, max_length=100)
    account: str | None = Field(default=None, max_length=100)
    balance: str | None = Field(default=None, max_length=100)
    date_formats: list[str] = Field(default_factory=lambda: list(DEFAULT_DATE_FORMATS),
                                    min_length=1, max_length=20)

    @field_validator("date_formats")
    @classmethod
    def formats_have_directives(cls, value: list[str]) -> list[str]:
        if any("%" not in fmt or len(fmt) > 30 for fmt in value):
            raise ValueError("date_formats must be strptime patterns")
        return value

    @model_validator(mode="after")
    def amount_columns(self):
        if self.amount and (self.credit or self.debit):
            raise ValueError("Use either amount or credit/debit columns, not both")
        if not self.amount and not (self.credit or self.debit):
            raise ValueError("A credit, debit or amount column is required")
        return self


@dataclass
class ParsedRow:
    row_number: int
    booked_on: date
    description: str
    amount_paise: int
    reference: str | None
    account: str
    balance_paise: int | None


@dataclass
class ParseResult:
    rows: list[ParsedRow] = field(default_factory=list)
    errors: list[dict] = field(default_factory=list)
    warnings: list[dict] = field(default_factory=list)
    row_count: int = 0
    rejected: int = 0


def normalize_reference(value: str | None) -> str | None:
    cleaned = re.sub(r"[^A-Z0-9]", "", (value or "").upper())
    return cleaned or None


def normalize_description(value: str | None) -> str:
    text = re.sub(r"[\x00-\x1f\x7f]", " ", value or "")
    return re.sub(r"\s+", " ", text).strip()[:500]


def parse_amount(raw: str | None) -> int | None:
    """Parse '1,23,456.50', '(500.00)', '500 CR', 'INR 10.5' into paise. Blank -> None."""
    text = (raw or "").strip().upper()
    if text in ("", "-", "0", "0.0", "0.00"):
        return None if text in ("", "-") else 0
    negative = False
    if text.startswith("(") and text.endswith(")"):
        negative, text = True, text[1:-1]
    if text.endswith("DR"):
        negative, text = True, text[:-2]
    elif text.endswith("CR"):
        text = text[:-2]
    text = text.replace("INR", "").replace("RS.", "").replace("₹", "")
    text = text.replace(",", "").replace(" ", "")
    if text.startswith("-"):
        negative, text = not negative, text[1:]
    elif text.startswith("+"):
        text = text[1:]
    if not re.fullmatch(r"\d+(\.\d{1,2})?", text):
        raise ValueError(f"Invalid amount {raw!r}")
    paise = int((Decimal(text) * 100).quantize(Decimal(1), rounding=ROUND_HALF_UP))
    if paise > MAX_PAISE:
        raise ValueError("Amount is implausibly large")
    return -paise if negative else paise


def parse_date(raw: str, formats: list[str]) -> date:
    text = (raw or "").strip()
    # Some exports append a time ("15/12/2026 10:31:00"); keep the date.
    candidates = [text, text.split(" ")[0]] if " " in text else [text]
    for candidate in candidates:
        for fmt in formats:
            try:
                return datetime.strptime(candidate, fmt).date()
            except ValueError:
                continue
    raise ValueError(f"Unrecognized date {raw!r}")


def extract_reference(description: str) -> str | None:
    upper = description.upper()
    for pattern in _UTR_PATTERNS:
        match = pattern.search(upper)
        if match:
            return match.group(1)
    return None


def classify(amount_paise: int, description: str) -> str:
    if amount_paise < 0:
        return "debit"
    upper = description.upper()
    if _GATEWAY.search(upper):
        return "gateway_settlement"
    if _CASH_DEPOSIT.search(upper):
        return "cash_deposit"
    return "customer_receipt"


def infer_method(description: str, reference: str | None) -> str:
    """Payment method for a confirmed bank credit: 'upi' or 'bank' (NEFT/RTGS/IMPS/other)."""
    return "upi" if "UPI" in description.upper() else "bank"


def decode_csv(content: bytes) -> str:
    for encoding in ("utf-8-sig", "cp1252"):
        try:
            return content.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise BadRequest("Statement is not a readable text CSV")


def detect_mapping(header: list[str]) -> ColumnMapping:
    lowered = {h.strip().lower(): h for h in header}
    found: dict[str, str] = {}
    for key, aliases in HEADER_ALIASES.items():
        for alias in aliases:
            if alias in lowered:
                found[key] = lowered[alias]
                break
    if "date" not in found or "description" not in found:
        raise BadRequest("Could not detect date and description columns; supply a mapping")
    try:
        return ColumnMapping(**found)
    except ValueError:
        raise BadRequest("Could not detect amount columns; supply a mapping")


def parse_statement(content: bytes, mapping: ColumnMapping | None,
                    account_identifier: str) -> tuple[ParseResult, ColumnMapping]:
    settings = get_settings()
    text = decode_csv(content)
    sample = text[:8192]
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=",;\t|")
    except csv.Error:
        dialect = csv.excel
    reader = list(csv.reader(io.StringIO(text), dialect))
    # Banks often put preamble lines above the header: find the header row.
    header_index = None
    for index, row in enumerate(reader[:30]):
        cells = {c.strip().lower() for c in row}
        if mapping is not None:
            if mapping.date.strip().lower() in cells:
                header_index = index
                break
        elif cells & set(HEADER_ALIASES["date"]) and cells & set(HEADER_ALIASES["description"]):
            header_index = index
            break
    if header_index is None:
        raise BadRequest("Statement header row not found for the given column mapping")
    header = [h.strip() for h in reader[header_index]]
    mapping = mapping or detect_mapping(header)
    positions = {h.lower(): i for i, h in enumerate(header)}
    wanted = {k: getattr(mapping, k) for k in ("date", "description", "credit", "debit",
                                               "amount", "reference", "account", "balance")}
    missing = [v for v in wanted.values() if v and v.strip().lower() not in positions]
    if missing:
        raise BadRequest(f"Columns not found in statement: {', '.join(missing)}")
    column = {k: positions[v.strip().lower()] for k, v in wanted.items() if v}
    body = reader[header_index + 1:]
    if len(body) > settings.max_statement_rows:
        raise BadRequest(f"Statement has more than {settings.max_statement_rows} rows")
    result = ParseResult()

    def cell(row: list[str], key: str) -> str:
        index = column.get(key)
        return row[index].strip() if index is not None and index < len(row) else ""

    for offset, row in enumerate(body):
        row_number = header_index + offset + 2  # 1-based line number in the file
        if not any(c.strip() for c in row):
            continue
        result.row_count += 1
        try:
            if len(row) < len(header) and len(row) <= max(column.values()):
                raise ValueError("Row has fewer columns than the header")
            if len(row) > len(header) and any(c.strip() for c in row[len(header):]):
                # Typically an unquoted "1,000.00": never guess which part is the amount.
                raise ValueError("Row has more columns than the header (unquoted comma?)")
            booked_on = parse_date(cell(row, "date"), mapping.date_formats)
            description = normalize_description(cell(row, "description"))
            if mapping.amount:
                amount = parse_amount(cell(row, "amount"))
            else:
                credit = parse_amount(cell(row, "credit")) if mapping.credit else None
                debit = parse_amount(cell(row, "debit")) if mapping.debit else None
                if credit and debit:
                    raise ValueError("Row has both credit and debit amounts")
                if credit is not None and credit < 0 or debit is not None and debit < 0:
                    raise ValueError("Credit and debit columns must not be negative")
                amount = credit if credit else (-debit if debit else None)
            if not amount:
                raise ValueError("Row has no non-zero amount")
            balance = parse_amount(cell(row, "balance")) if mapping.balance else None
            reference = normalize_reference(cell(row, "reference")) if mapping.reference else None
            reference = reference or normalize_reference(extract_reference(description))
            account = (cell(row, "account") if mapping.account else "") or account_identifier
            result.rows.append(ParsedRow(row_number, booked_on, description, amount,
                                         reference, account.strip()[:64], balance))
        except ValueError as exc:
            result.rejected += 1
            if len(result.errors) < MAX_REPORTED_ERRORS:
                result.errors.append({"row": row_number, "error": str(exc)[:200]})
    check_running_balance(result)
    return result, mapping


def check_running_balance(result: ParseResult) -> None:
    """Warn (never reject) when a supplied running balance does not reconcile."""
    rows = [r for r in result.rows if r.balance_paise is not None]
    if len(rows) < 2:
        return
    ordered = rows if rows[0].booked_on <= rows[-1].booked_on else list(reversed(rows))
    for previous, current in itertools.pairwise(ordered):
        if previous.balance_paise + current.amount_paise != current.balance_paise \
                and len(result.warnings) < MAX_REPORTED_ERRORS:
                result.warnings.append({"row": current.row_number,
                                        "warning": "Running balance does not reconcile"})


def fingerprint(organization_id: UUID, row: ParsedRow, occurrence: int) -> str:
    """Stable, account-scoped identity of a bank movement.

    The running balance disambiguates identical same-day movements when supplied; otherwise
    the occurrence index of identical rows within the file does.
    """
    disambiguator = (f"bal:{row.balance_paise}" if row.balance_paise is not None
                     else f"occ:{occurrence}")
    identity = row.reference or normalize_reference(row.description) or ""
    raw = "|".join([str(organization_id), row.account.upper(), row.booked_on.isoformat(),
                    str(row.amount_paise), identity, disambiguator])
    return hashlib.sha256(raw.encode()).hexdigest()


def booked_at(day: date) -> datetime:
    return datetime.combine(day, time(0, 0), tzinfo=ZoneInfo(get_settings().business_timezone))


@dataclass
class ImportOutcome:
    statement: BankStatementImport
    duplicate_file: bool
    warnings: list[dict]


def import_statement(session: Session, organization_id: UUID, actor_id: UUID, filename: str,
                     content_type: str, content: bytes, mapping: ColumnMapping | None,
                     account_identifier: str = "") -> ImportOutcome:
    settings = get_settings()
    if len(content) > settings.max_statement_upload_bytes:
        raise BadRequest("Statement exceeds the size limit")
    content_type = (content_type or "").split(";")[0].strip().lower() or "text/csv"
    if content_type not in STATEMENT_CONTENT_TYPES:
        raise BadRequest("Only CSV bank statements are supported")
    if not content:
        raise BadRequest("Uploaded file is empty")
    if content[:4] == b"PK\x03\x04" or b"\x00" in content[:4096]:
        raise BadRequest("Excel or binary files are not supported; export the statement as CSV")
    account_identifier = re.sub(r"\s+", "", account_identifier or "")[:64]
    digest = hashlib.sha256(content).hexdigest()
    existing = session.scalar(select(BankStatementImport).where(
        BankStatementImport.organization_id == organization_id,
        BankStatementImport.sha256 == digest))
    if existing is not None:
        return ImportOutcome(existing, True, [])
    parsed, mapping = parse_statement(content, mapping, account_identifier)
    if parsed.row_count == 0:
        raise BadRequest("Statement contains no transactions")
    document = store_document(session, organization_id, None, filename, "text/csv", content,
                              source="staff", uploaded_by=actor_id,
                              document_type="bank_statement",
                              max_bytes=settings.max_statement_upload_bytes)
    statement = BankStatementImport(
        organization_id=organization_id, filename=document.filename, sha256=digest,
        imported_by=actor_id, status="processing", account_identifier=account_identifier,
        column_mapping=mapping.model_dump(), row_count=parsed.row_count,
        size_bytes=len(content))
    session.add(statement)
    session.flush()
    occurrences: dict[tuple, int] = {}
    values = []
    for row in parsed.rows:
        key = (row.account, row.booked_on, row.amount_paise, row.reference, row.description)
        occurrences[key] = occurrences.get(key, 0) + 1
        classification = classify(row.amount_paise, row.description)
        values.append({
            "organization_id": organization_id, "import_id": statement.id,
            "external_id": row.reference, "fingerprint": fingerprint(organization_id, row,
                                                               occurrences[key]),
            "booked_at": booked_at(row.booked_on), "amount_paise": row.amount_paise,
            "reference": row.reference, "description": row.description,
            "account_identifier": row.account, "balance_paise": row.balance_paise,
            "direction": "credit" if row.amount_paise > 0 else "debit",
            "classification": classification, "row_number": row.row_number,
            # Debits are outgoing money, not receivables; they never need matching.
            "status": "ignored" if classification == "debit" else "unmatched"})
    inserted = 0
    for start in range(0, len(values), 500):
        chunk = values[start:start + 500]
        # Any unique conflict (fingerprint or account reference) means "already imported".
        result = session.execute(insert(BankTransaction).values(chunk)
                                 .on_conflict_do_nothing().returning(BankTransaction.id))
        inserted += len(result.all())
    dates = [r.booked_on for r in parsed.rows]
    statement.imported_count = inserted
    statement.duplicate_count = len(values) - inserted
    statement.rejected_count = parsed.rejected
    statement.errors = (parsed.errors + parsed.warnings) or None
    statement.statement_from = min(dates) if dates else None
    statement.statement_to = max(dates) if dates else None
    balanced = [r for r in parsed.rows if r.balance_paise is not None]
    if balanced:
        ordered = balanced if balanced[0].booked_on <= balanced[-1].booked_on \
            else list(reversed(balanced))
        statement.opening_balance_paise = ordered[0].balance_paise - ordered[0].amount_paise
        statement.closing_balance_paise = ordered[-1].balance_paise
    statement.status = "completed" if parsed.rows else "failed"
    session.flush()
    audit(session, organization_id, "bank_statement.imported", "bank_statement_import",
          statement.id, actor_id=actor_id,
          after={"filename": statement.filename, "rows": parsed.row_count,
                 "imported": inserted, "duplicates": statement.duplicate_count,
                 "rejected": statement.rejected_count, "document_id": str(document.id)})
    return ImportOutcome(statement, False, parsed.warnings)
