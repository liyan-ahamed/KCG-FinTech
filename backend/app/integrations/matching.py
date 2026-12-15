"""Stable pure-data interface for an external reconciliation recommender.

Schema version 1.1 (Phase 5) only adds optional fields to version 1.0, so a recommender
written against 1.0 keeps working. The recommender receives read-only features and returns
ranked candidate invoice sets. It never writes financial records: every result requires
accountant review, and the backend validates every returned invoice identifier and amount
against the organization's own open invoices before showing it.

Scores are ranking scores in [0, 1]. They are not treated as calibrated probabilities unless
the recommender declares `scores_calibrated=True` *and* the deployment has verified
calibration (setting RECONCILIATION_MODEL_CALIBRATED).
"""

from datetime import date, datetime
from typing import Protocol
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

SCHEMA_VERSION = "1.1"


class IncomingTransaction(BaseModel):
    id: UUID
    organization_id: UUID
    booked_at: datetime
    amount_paise: int
    reference: str | None = None
    external_id: str | None = None
    # 1.1 additions
    description: str | None = None
    account_identifier: str | None = None
    payer_name: str | None = None


class CandidateInvoice(BaseModel):
    id: UUID
    customer_id: UUID
    number: str
    outstanding_paise: int = Field(gt=0)
    due_date: datetime | None = None
    # 1.1 additions
    issue_date: date | None = None
    total_paise: int | None = None


class CustomerFeatures(BaseModel):
    id: UUID
    name: str
    external_ref: str | None = None


class HistoricalPaymentFeatures(BaseModel):
    customer_id: UUID
    transaction_reference: str | None = None
    days_from_due: int | None = None
    amount_paise: int = Field(gt=0)
    # 1.1 addition: the bank narration of a previously verified payment from this customer.
    description: str | None = None


class MatchInput(BaseModel):
    transaction: IncomingTransaction
    candidates: list[CandidateInvoice]
    customers: list[CustomerFeatures]
    history: list[HistoricalPaymentFeatures] = Field(default_factory=list)
    schema_version: str = SCHEMA_VERSION


class CandidateAllocation(BaseModel):
    invoice_id: UUID
    amount_paise: int = Field(gt=0)


class MatchCandidate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    invoice_ids: list[UUID] = Field(min_length=1)
    score: float = Field(ge=0, le=1)
    factors: dict[str, str | int | float | bool]
    # 1.1: proposed split of the payment across invoice_ids (partial/multi-invoice).
    allocations: list[CandidateAllocation] | None = None

    @model_validator(mode="after")
    def allocations_cover_invoices(self):
        if len(set(self.invoice_ids)) != len(self.invoice_ids):
            raise ValueError("invoice_ids must be unique")
        if self.allocations is not None:
            ids = [a.invoice_id for a in self.allocations]
            if sorted(map(str, ids)) != sorted(map(str, self.invoice_ids)):
                raise ValueError("allocations must cover exactly invoice_ids")
        return self


class MatchResult(BaseModel):
    candidates: list[MatchCandidate]
    model_version: str = Field(min_length=1)
    requires_manual_review: bool = True
    # 1.1 additions
    no_match: bool = False
    scores_calibrated: bool = False

    @model_validator(mode="after")
    def no_automatic_financial_write(self):
        if not self.requires_manual_review:
            raise ValueError("Matching results always require accountant review")
        if not self.candidates and not self.no_match:
            raise ValueError("An empty candidate list must be reported as no_match")
        return self


class Matcher(Protocol):
    def recommend(self, input_data: MatchInput) -> MatchResult: ...
