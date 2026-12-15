"""Phase 5 API contracts. Money is integer INR paise; dates are ISO dates; times UTC."""

from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from app.models.phase5 import EXTERNAL_METHODS
from app.services.payment_safety import AllocationLine
from app.services.three_way import POLineIn, ReceiptLineIn

ExternalMethod = Literal[EXTERNAL_METHODS]  # type: ignore[valid-type]
TxnStatus = Literal["unmatched", "recommended", "partially_matched", "confirmed", "ignored"]
Classification = Literal["customer_receipt", "gateway_settlement", "cash_deposit", "debit",
                         "other"]


class Body(BaseModel):
    model_config = ConfigDict(extra="forbid")


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


class Reason(Body):
    reason: str = Field(min_length=1, max_length=500)


# -- bank statements ------------------------------------------------------------------------

class StatementImportOut(ORM):
    id: UUID
    filename: str
    sha256: str
    status: str
    account_identifier: str
    column_mapping: dict | None
    row_count: int
    imported_count: int
    duplicate_count: int
    rejected_count: int
    errors: list | None
    statement_from: date | None
    statement_to: date | None
    opening_balance_paise: int | None
    closing_balance_paise: int | None
    imported_by: UUID
    created_at: datetime


class StatementImportResult(BaseModel):
    statement: StatementImportOut
    duplicate_file: bool = Field(description="Same file was imported before; nothing changed")
    warnings: list[dict]


class BankTransactionOut(ORM):
    id: UUID
    import_id: UUID
    booked_at: datetime
    amount_paise: int
    direction: Literal["credit", "debit"]
    description: str
    reference: str | None
    account_identifier: str
    balance_paise: int | None
    classification: Classification
    status: TxnStatus
    row_number: int | None
    review_note: str | None
    created_at: datetime
    currency: Literal["INR"] = "INR"


class Reclassify(Body):
    classification: Literal["customer_receipt", "gateway_settlement", "cash_deposit", "other"]
    reason: str = Field(min_length=1, max_length=500)


# -- reconciliation -------------------------------------------------------------------------

class RecommendationOut(ORM):
    id: UUID
    transaction_id: UUID
    engine: Literal["rule_based", "ml"]
    model_version: str
    fallback_reason: str | None
    candidates: list | None
    no_match: bool
    scores_calibrated: bool = Field(description="False: scores are ranking scores, not "
                                                "probabilities")
    requires_review: bool
    status: str
    created_at: datetime


class DecisionOut(ORM):
    id: UUID
    transaction_id: UUID
    recommendation_id: UUID | None
    payment_id: UUID | None
    actor_id: UUID
    action: str
    reason: str | None
    allocations: list | None
    recommended_invoice_ids: list | None
    model_version: str | None
    engine: str | None
    created_at: datetime


class ConfirmMatch(Body):
    allocations: list[AllocationLine] = Field(default_factory=list, max_length=50)
    customer_id: UUID | None = Field(default=None, description="Required when allocations "
                                                               "is empty (book as unapplied)")
    recommendation_id: UUID | None = None
    acknowledge_ambiguity: bool = False
    reason: str | None = Field(default=None, max_length=500)


class RejectRecommendation(Body):
    recommendation_id: UUID
    reason: str = Field(min_length=1, max_length=500)


class SettlementLink(Body):
    payment_ids: list[UUID] = Field(min_length=1, max_length=500)
    note: str | None = Field(default=None, max_length=500)


class TransactionDetail(BaseModel):
    transaction: BankTransactionOut
    remaining_paise: int
    payment_id: UUID | None
    latest_recommendation: RecommendationOut | None
    decisions: list[DecisionOut]


class ConfirmResult(BaseModel):
    transaction: BankTransactionOut
    payment_id: UUID
    decision: DecisionOut
    unapplied_paise: int


# -- external payments ----------------------------------------------------------------------

class SubmissionOut(ORM):
    id: UUID
    customer_id: UUID
    invoice_id: UUID | None
    method: str
    amount_paise: int
    paid_on: date
    reference: str
    payer_name: str | None
    note: str | None
    document_id: UUID | None
    status: Literal["pending", "verified", "rejected", "cancelled"]
    submitted_by_type: str
    bank_transaction_id: UUID | None
    payment_id: UUID | None
    reviewed_at: datetime | None
    review_note: str | None
    created_at: datetime
    currency: Literal["INR"] = "INR"


class PortalSubmissionOut(BaseModel):
    """What the customer sees: never internal reviewer ids or bank data."""
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    invoice_id: UUID | None
    method: str
    amount_paise: int
    paid_on: date
    reference: str
    status: Literal["pending", "verified", "rejected", "cancelled"]
    review_note: str | None
    created_at: datetime
    currency: Literal["INR"] = "INR"


class StaffSubmissionCreate(Body):
    customer_id: UUID
    invoice_id: UUID | None = None
    method: ExternalMethod
    amount_paise: int = Field(gt=0, le=10**12)
    paid_on: date
    reference: str = Field(min_length=6, max_length=100)
    payer_name: str | None = Field(default=None, max_length=200)
    note: str | None = Field(default=None, max_length=1000)


class CandidateTxnOut(BaseModel):
    transaction: BankTransactionOut
    reasons: list[str]


class SubmissionDetail(BaseModel):
    submission: SubmissionOut
    candidate_transactions: list[CandidateTxnOut]


class VerifySubmission(Body):
    bank_transaction_id: UUID
    allocations: list[AllocationLine] | None = Field(
        default=None, max_length=50,
        description="Defaults to the reported invoice, up to its balance")
    acknowledge_differences: bool = False
    note: str | None = Field(default=None, max_length=500)


# -- cash, cheques, deposits ----------------------------------------------------------------

class CashCreate(Body):
    customer_id: UUID
    amount_paise: int = Field(gt=0, le=10**12)
    received_on: date
    received_by: UUID = Field(description="Employee who physically received the cash")
    voucher_number: str = Field(min_length=1, max_length=40)
    allocations: list[AllocationLine] = Field(default_factory=list, max_length=50)
    note: str | None = Field(default=None, max_length=300)


class ApproveWithAllocations(Body):
    allocations: list[AllocationLine] | None = Field(default=None, max_length=50)


class ChequeCreate(Body):
    customer_id: UUID
    amount_paise: int = Field(gt=0, le=10**12)
    cheque_number: str = Field(min_length=6, max_length=12)
    bank_name: str = Field(min_length=2, max_length=100)
    cheque_date: date
    received_on: date
    received_by: UUID
    allocations: list[AllocationLine] = Field(default_factory=list, max_length=50)


class ChequeClear(Body):
    bank_transaction_id: UUID
    allocations: list[AllocationLine] | None = Field(default=None, max_length=50)


class OfflinePaymentOut(ORM):
    id: UUID
    customer_id: UUID | None
    amount_paise: int
    method: Literal["cash", "cheque"]
    status: str
    external_reference: str | None
    received_on: date | None
    received_by: UUID | None
    recorded_by: UUID | None
    approved_by: UUID | None
    approved_at: datetime | None
    allocation_plan: list | None
    instrument_number: str | None
    instrument_bank: str | None
    instrument_date: date | None
    cleared_at: datetime | None
    bank_transaction_id: UUID | None
    cancelled_at: datetime | None
    cancel_reason: str | None
    requires_review: bool
    review_reason: str | None
    created_at: datetime
    currency: Literal["INR"] = "INR"


class DepositCreate(Body):
    amount_paise: int = Field(gt=0, le=10**12)
    deposited_on: date
    reference: str = Field(min_length=1, max_length=100, description="Deposit slip number")
    account_identifier: str = Field(default="", max_length=64)
    note: str | None = Field(default=None, max_length=500)


class DepositMatch(Body):
    bank_transaction_id: UUID


class DepositOut(ORM):
    id: UUID
    amount_paise: int
    deposited_on: date
    deposited_by: UUID
    reference: str
    account_identifier: str
    status: Literal["recorded", "matched", "reversed"]
    bank_transaction_id: UUID | None
    note: str | None
    created_at: datetime
    currency: Literal["INR"] = "INR"


class CashLedgerOut(ORM):
    id: UUID
    amount_paise: int
    source_type: str
    source_id: UUID
    description: str
    entry_date: date | None
    created_at: datetime


# -- documents, duplicates, procurement -----------------------------------------------------

class ExtractionOut(ORM):
    id: UUID
    document_id: UUID
    document_type: str
    status: str
    extractor: str | None
    extractor_version: str | None
    extracted: dict | None
    field_confidence: dict | None
    error: str | None
    verified_data: dict | None
    verified_by: UUID | None
    verified_at: datetime | None
    applied_entity_type: str | None
    applied_entity_id: UUID | None
    created_at: datetime


class VerifyExtraction(Body):
    data: dict = Field(description="Verified values; schema depends on document_type")


class DuplicateCheckDraft(Body):
    kind: Literal["receivable", "payable"] = "receivable"
    number: str = Field(min_length=1, max_length=80)
    customer_id: UUID | None = None
    supplier_id: UUID | None = None
    total_paise: int = Field(ge=0, le=10**12)
    issue_date: date | None = None
    text: str = Field(default="", max_length=20_000)


class DuplicateWarningOut(BaseModel):
    invoice_id: UUID
    invoice_number: str | None = None
    score: float
    factors: dict


class DuplicateCheckOut(BaseModel):
    warnings: list[DuplicateWarningOut]
    engine: Literal["teammate", "deterministic_baseline"]
    version: str
    fallback_reason: str | None
    note: str = "Warnings only. Records are never merged or deleted automatically."


class POCreate(Body):
    supplier_id: UUID
    number: str = Field(min_length=1, max_length=80)
    order_date: date | None = None
    notes: str | None = Field(default=None, max_length=1000)
    lines: list[POLineIn] = Field(min_length=1, max_length=500)


class GoodsReceiptCreate(Body):
    number: str = Field(min_length=1, max_length=80)
    received_on: date
    lines: list[ReceiptLineIn] = Field(min_length=1, max_length=500)


class ThreeWayRequest(Body):
    purchase_order_id: UUID
    item_product_codes: dict[UUID, str] | None = Field(
        default=None, description="Map invoice item ids to PO product codes when the "
                                  "invoice lines carry none")


class ThreeWayOut(ORM):
    id: UUID
    invoice_id: UUID
    purchase_order_id: UUID
    status: Literal["matched", "discrepancy", "resolved"]
    discrepancies: list
    summary: dict
    payment_hold: bool
    checked_by: UUID | None
    resolved_by: UUID | None
    resolved_at: datetime | None
    resolution_note: str | None
    created_at: datetime


class ResolveNote(Body):
    note: str = Field(min_length=5, max_length=1000)
