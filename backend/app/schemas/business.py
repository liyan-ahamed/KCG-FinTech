"""Version 1 request and response contracts. All money fields are integer INR paise."""

from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator


class Response(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    created_at: datetime


class Money(BaseModel):
    amount_paise: int = Field(gt=0)
    currency: Literal["INR"] = "INR"


class UserCreate(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    full_name: str = Field(min_length=1, max_length=160)
    password: str = Field(min_length=12)


class UserResponse(Response):
    email: str
    full_name: str
    is_active: bool


class TokenPair(BaseModel):
    access_token: str
    refresh_token: str
    token_type: Literal["bearer"] = "bearer"


class RefreshTokenResponse(Response):
    user_id: UUID
    expires_at: datetime
    revoked_at: datetime | None


class OrganizationCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    slug: str = Field(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$", max_length=100)


class OrganizationResponse(Response):
    name: str
    slug: str
    is_demo: bool


class MembershipCreate(BaseModel):
    user_id: UUID
    role: Literal["owner", "admin", "accountant", "staff"]


class MembershipResponse(Response, MembershipCreate):
    organization_id: UUID


class PartyCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    email: str | None = None
    external_ref: str | None = Field(default=None, max_length=100)


class PartyUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    email: str | None = None


class CustomerCreate(PartyCreate):
    phone: str | None = Field(default=None, max_length=30)


class CustomerResponse(Response, CustomerCreate):
    organization_id: UUID


class SupplierResponse(Response, PartyCreate):
    organization_id: UUID


class InvoiceItemCreate(BaseModel):
    description: str = Field(min_length=1, max_length=500)
    quantity: int = Field(gt=0)
    unit_price_paise: int = Field(ge=0)


class InvoiceCreate(BaseModel):
    customer_id: UUID
    number: str = Field(min_length=1, max_length=80)
    due_date: date | None = None
    items: list[InvoiceItemCreate] = Field(min_length=1)


class InvoiceResponse(Response):
    organization_id: UUID
    customer_id: UUID
    number: str
    due_date: date | None
    status: Literal["draft", "issued", "void"]
    total_paise: int = Field(ge=0)
    outstanding_paise: int = Field(ge=0)
    currency: Literal["INR"] = "INR"


class DocumentCreate(BaseModel):
    invoice_id: UUID | None = None
    filename: str = Field(min_length=1, max_length=255)
    content_type: str = Field(min_length=1, max_length=100)
    sha256: str = Field(pattern=r"^[a-fA-F0-9]{64}$")


class DocumentResponse(Response, DocumentCreate):
    organization_id: UUID


class PortalTokenResponse(Response):
    customer_id: UUID
    expires_at: datetime
    revoked_at: datetime | None


class PortalTokenCreate(BaseModel):
    customer_id: UUID
    expires_at: datetime


class PaymentCreate(Money):
    customer_id: UUID | None = None
    method: Literal["razorpay", "bank", "upi", "cash"]
    external_reference: str | None = Field(default=None, max_length=150)


class PaymentResponse(Response):
    organization_id: UUID
    customer_id: UUID | None
    amount_paise: int = Field(gt=0)
    status: Literal["pending", "confirmed", "failed", "refunded"]
    method: Literal["razorpay", "bank", "upi", "cash"]


class AllocationCreate(Money):
    invoice_id: UUID


class AllocationResponse(Response):
    payment_id: UUID
    invoice_id: UUID
    amount_paise: int = Field(gt=0)
    status: Literal["active", "reversed"]


class PaymentLinkResponse(Response):
    invoice_id: UUID
    url: str
    status: str


class WebhookEventResponse(Response):
    provider: str
    provider_event_id: str
    status: str
    processed_at: datetime | None


class OutboxEventResponse(Response):
    topic: str
    aggregate_id: UUID
    status: Literal["pending", "published", "processed", "dead"]
    attempts: int = Field(ge=0)


class AdjustmentCreate(BaseModel):
    invoice_id: UUID
    amount_paise: int
    reason: str = Field(min_length=1, max_length=500)

    @field_validator("amount_paise")
    @classmethod
    def nonzero(cls, value: int) -> int:
        if value == 0:
            raise ValueError("Adjustment must be nonzero")
        return value


class DisputeCreate(BaseModel):
    invoice_id: UUID
    reason: str = Field(min_length=1)


class DisputeResponse(Response, DisputeCreate):
    customer_id: UUID
    status: Literal["open", "reviewing", "resolved", "rejected"]


class DisputeMessageCreate(BaseModel):
    body: str = Field(min_length=1)


class DisputeMessageResponse(Response, DisputeMessageCreate):
    dispute_id: UUID
    sender_type: Literal["customer", "staff", "system"]


class DocumentRequestCreate(BaseModel):
    description: str = Field(min_length=1, max_length=500)


class DocumentRequestResponse(Response, DocumentRequestCreate):
    dispute_id: UUID
    status: Literal["open", "submitted", "accepted", "rejected"]
    document_id: UUID | None


class AgreementCreate(BaseModel):
    invoice_id: UUID
    proposed_due_date: date | None = None


class InstalmentCreate(Money):
    due_date: date


class AgreementResponse(Response, AgreementCreate):
    status: Literal["proposed", "accepted", "rejected", "cancelled"]


class InstalmentResponse(Response, InstalmentCreate):
    agreement_id: UUID


class BankImportCreate(BaseModel):
    filename: str = Field(min_length=1, max_length=255)
    sha256: str = Field(pattern=r"^[a-fA-F0-9]{64}$")


class BankImportResponse(Response, BankImportCreate):
    organization_id: UUID
    imported_by: UUID


class BankTransactionCreate(BaseModel):
    external_id: str | None = None
    booked_at: datetime
    amount_paise: int
    reference: str | None = None

    @field_validator("amount_paise")
    @classmethod
    def nonzero(cls, value: int) -> int:
        if value == 0:
            raise ValueError("Transaction amount must be nonzero")
        return value


class BankTransactionResponse(Response, BankTransactionCreate):
    status: Literal["unmatched", "recommended", "confirmed", "ignored"]


class RecommendationResponse(Response):
    transaction_id: UUID
    candidate_invoice_ids: list[UUID]
    scores: dict[str, float]
    factors: dict[str, str | int | float | bool]
    model_version: str
    requires_review: bool


class ReconciliationDecisionCreate(BaseModel):
    transaction_id: UUID
    recommendation_id: UUID | None = None
    action: Literal["confirmed", "corrected", "rejected"]
    allocations: list[AllocationCreate] = Field(default_factory=list)
    reason: str | None = None


class ReconciliationDecisionResponse(Response):
    transaction_id: UUID
    action: Literal["confirmed", "corrected", "rejected"]
    actor_id: UUID
    payment_id: UUID | None


class CashLedgerResponse(Response):
    organization_id: UUID
    amount_paise: int
    source_type: str
    source_id: UUID
    description: str


class ObligationCreate(Money):
    supplier_id: UUID | None = None
    description: str = Field(min_length=1, max_length=500)
    due_date: date


class ObligationResponse(Response, ObligationCreate):
    status: Literal["planned", "paid", "cancelled"]


class WorkingCapitalResponse(BaseModel):
    as_of: datetime
    cash_paise: int
    receivables_paise: int
    obligations_paise: int
    net_paise: int


class FinancingRequestCreate(BaseModel):
    invoice_id: UUID
    requested_paise: int = Field(gt=0)


class FinancingOfferResponse(Response):
    request_id: UUID
    advance_paise: int = Field(gt=0)
    fee_paise: int = Field(ge=0)
    repayment_paise: int = Field(gt=0)
    simulated: Literal[True] = True


class AuditLogResponse(Response):
    organization_id: UUID
    actor_id: UUID | None
    action: str
    entity_type: str
    entity_id: UUID
    before: dict | None
    after: dict | None
