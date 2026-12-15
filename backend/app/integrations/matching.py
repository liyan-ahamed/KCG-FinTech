"""Stable pure-data interface for an external reconciliation recommender."""

from datetime import datetime
from typing import Protocol
from uuid import UUID

from pydantic import BaseModel, Field, model_validator


class IncomingTransaction(BaseModel):
    id: UUID
    organization_id: UUID
    booked_at: datetime
    amount_paise: int
    reference: str | None = None
    external_id: str | None = None


class CandidateInvoice(BaseModel):
    id: UUID
    customer_id: UUID
    number: str
    outstanding_paise: int = Field(gt=0)
    due_date: datetime | None = None


class CustomerFeatures(BaseModel):
    id: UUID
    name: str
    external_ref: str | None = None


class HistoricalPaymentFeatures(BaseModel):
    customer_id: UUID
    transaction_reference: str | None = None
    days_from_due: int | None = None
    amount_paise: int = Field(gt=0)


class MatchInput(BaseModel):
    transaction: IncomingTransaction
    candidates: list[CandidateInvoice]
    customers: list[CustomerFeatures]
    history: list[HistoricalPaymentFeatures] = Field(default_factory=list)


class MatchCandidate(BaseModel):
    invoice_ids: list[UUID] = Field(min_length=1)
    score: float = Field(ge=0, le=1)
    factors: dict[str, str | int | float | bool]


class MatchResult(BaseModel):
    candidates: list[MatchCandidate]
    model_version: str = Field(min_length=1)
    requires_manual_review: bool = True

    @model_validator(mode="after")
    def no_automatic_financial_write(self):
        if not self.requires_manual_review:
            raise ValueError("Matching results always require accountant review")
        return self


class Matcher(Protocol):
    def recommend(self, input_data: MatchInput) -> MatchResult: ...
