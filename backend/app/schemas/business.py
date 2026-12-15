"""Version 1 request and response contracts. All money fields are integer INR paise."""

from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

EMAIL_PATTERN = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"
Role = Literal["owner", "admin", "accountant", "staff", "auditor"]
MAX_QUANTITY = 1_000_000
MAX_UNIT_PRICE_PAISE = 10_000_000_000_000  # INR 100 billion; keeps totals within BIGINT.


class Response(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    created_at: datetime


class Money(BaseModel):
    amount_paise: int = Field(gt=0)
    currency: Literal["INR"] = "INR"


class UserCreate(BaseModel):
    email: str = Field(min_length=3, max_length=320, pattern=EMAIL_PATTERN)
    full_name: str = Field(min_length=1, max_length=160)
    password: str = Field(min_length=12, max_length=128)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        return value.strip().lower()


class LoginRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=1, max_length=128)


class RefreshRequest(BaseModel):
    refresh_token: str = Field(min_length=1, max_length=4096)


class UserResponse(Response):
    email: str
    full_name: str
    is_active: bool


class TokenPair(BaseModel):
    access_token: str
    refresh_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int = Field(description="Access token lifetime in seconds")


class RefreshTokenResponse(Response):
    user_id: UUID
    expires_at: datetime
    revoked_at: datetime | None


class OrganizationCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    slug: str = Field(pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$", max_length=100)


class OrganizationUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    slug: str | None = Field(default=None, pattern=r"^[a-z0-9]+(?:-[a-z0-9]+)*$", max_length=100)


class OrganizationResponse(Response):
    name: str
    slug: str
    is_demo: bool
    role: Role | None = Field(default=None, description="The caller's role in this organization")


class MembershipCreate(BaseModel):
    user_id: UUID | None = None
    email: str | None = Field(default=None, max_length=320)
    role: Role

    @model_validator(mode="after")
    def one_identifier(self):
        if (self.user_id is None) == (self.email is None):
            raise ValueError("Provide exactly one of user_id or email")
        if self.email:
            self.email = self.email.strip().lower()
        return self


class MembershipUpdate(BaseModel):
    role: Role


class MembershipResponse(Response):
    organization_id: UUID
    user_id: UUID
    role: Role
    is_active: bool
    email: str | None = None
    full_name: str | None = None


class PartyCreate(BaseModel):
    name: str = Field(min_length=1, max_length=200)
    email: str | None = Field(default=None, max_length=320, pattern=EMAIL_PATTERN)
    phone: str | None = Field(default=None, max_length=30)
    external_ref: str | None = Field(default=None, max_length=100)
    address: str | None = Field(default=None, max_length=500)
    gstin: str | None = Field(default=None, pattern=r"^[0-9A-Z]{15}$")


class PartyUpdate(BaseModel):
    name: str | None = Field(default=None, min_length=1, max_length=200)
    email: str | None = Field(default=None, max_length=320, pattern=EMAIL_PATTERN)
    phone: str | None = Field(default=None, max_length=30)
    external_ref: str | None = Field(default=None, max_length=100)
    address: str | None = Field(default=None, max_length=500)
    gstin: str | None = Field(default=None, pattern=r"^[0-9A-Z]{15}$")


class CustomerCreate(PartyCreate):
    pass


class SupplierCreate(PartyCreate):
    pass


class PartyResponse(Response, PartyCreate):
    organization_id: UUID
    archived_at: datetime | None
    updated_at: datetime


class CustomerResponse(PartyResponse):
    pass


class SupplierResponse(PartyResponse):
    pass


class PartyBalance(BaseModel):
    invoice_count: int
    open_invoice_count: int
    total_invoiced_paise: int
    outstanding_paise: int
    overdue_paise: int
    currency: Literal["INR"] = "INR"


class PartyDetailResponse(PartyResponse):
    balance: PartyBalance


class InvoiceItemCreate(BaseModel):
    description: str = Field(min_length=1, max_length=500)
    quantity: int = Field(gt=0, le=MAX_QUANTITY)
    unit_price_paise: int = Field(ge=0, le=MAX_UNIT_PRICE_PAISE)
    discount_paise: int = Field(default=0, ge=0, description="Absolute line discount")
    tax_rate_bps: int = Field(default=0, ge=0, le=10_000,
                              description="Tax rate in basis points, e.g. 1800 = 18%")

    @model_validator(mode="after")
    def discount_within_line(self):
        if self.discount_paise > self.quantity * self.unit_price_paise:
            raise ValueError("discount_paise exceeds line amount")
        return self


class InvoiceItemUpdate(BaseModel):
    description: str | None = Field(default=None, min_length=1, max_length=500)
    quantity: int | None = Field(default=None, gt=0, le=MAX_QUANTITY)
    unit_price_paise: int | None = Field(default=None, ge=0, le=MAX_UNIT_PRICE_PAISE)
    discount_paise: int | None = Field(default=None, ge=0)
    tax_rate_bps: int | None = Field(default=None, ge=0, le=10_000)


class InvoiceItemResponse(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    description: str
    quantity: int
    unit_price_paise: int
    discount_paise: int
    tax_rate_bps: int
    tax_paise: int
    line_total_paise: int
    position: int


class InvoiceCreate(BaseModel):
    kind: Literal["receivable", "payable"] = "receivable"
    customer_id: UUID | None = None
    supplier_id: UUID | None = None
    number: str = Field(min_length=1, max_length=80)
    issue_date: date | None = None
    due_date: date | None = None
    notes: str | None = Field(default=None, max_length=2000)
    items: list[InvoiceItemCreate] = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def party_matches_kind(self):
        if self.kind == "receivable" and (self.customer_id is None or self.supplier_id):
            raise ValueError("Receivable invoices require customer_id and no supplier_id")
        if self.kind == "payable" and (self.supplier_id is None or self.customer_id):
            raise ValueError("Payable invoices require supplier_id and no customer_id")
        if self.issue_date and self.due_date and self.due_date < self.issue_date:
            raise ValueError("due_date must not precede issue_date")
        return self


class InvoiceUpdate(BaseModel):
    """Draft-only edits. Amounts and statuses are never client-writable."""
    model_config = ConfigDict(extra="forbid")
    customer_id: UUID | None = None
    supplier_id: UUID | None = None
    number: str | None = Field(default=None, min_length=1, max_length=80)
    issue_date: date | None = None
    due_date: date | None = None
    notes: str | None = Field(default=None, max_length=2000)
    items: list[InvoiceItemCreate] | None = Field(default=None, min_length=1, max_length=500,
                                                  description="Replaces all items when given")


class InvoiceVoid(BaseModel):
    reason: str = Field(min_length=1, max_length=500)


class InvoicePaymentEntry(BaseModel):
    allocation_id: UUID
    payment_id: UUID
    amount_paise: int
    allocation_status: Literal["active", "reversed"]
    method: Literal["razorpay", "bank", "upi", "cash", "cheque"]
    payment_status: Literal["pending", "confirmed", "failed", "refunded", "cancelled"]
    allocated_at: datetime


class InvoiceResponse(Response):
    organization_id: UUID
    kind: Literal["receivable", "payable"]
    customer_id: UUID | None
    supplier_id: UUID | None
    number: str
    issue_date: date | None
    issued_at: datetime | None
    due_date: date | None
    status: Literal["draft", "issued", "void"]
    payment_status: Literal["unpaid", "partially_paid", "paid"]
    dispute_status: Literal["none", "open", "reviewing", "resolved", "rejected"]
    is_overdue: bool
    subtotal_paise: int = Field(ge=0)
    discount_paise: int = Field(ge=0)
    tax_paise: int = Field(ge=0)
    total_paise: int = Field(ge=0)
    adjustments_paise: int
    paid_paise: int = Field(ge=0)
    outstanding_paise: int
    currency: Literal["INR"] = "INR"
    notes: str | None
    voided_at: datetime | None
    void_reason: str | None
    updated_at: datetime


class InvoiceDetailResponse(InvoiceResponse):
    items: list[InvoiceItemResponse]
    payments: list[InvoicePaymentEntry]


class DocumentCreate(BaseModel):
    invoice_id: UUID | None = None
    filename: str = Field(min_length=1, max_length=255)
    content_type: str = Field(min_length=1, max_length=100)
    sha256: str = Field(pattern=r"^[a-fA-F0-9]{64}$")


class DocumentResponse(Response, DocumentCreate):
    organization_id: UUID


class PortalTokenResponse(Response):
    organization_id: UUID
    customer_id: UUID
    invoice_id: UUID | None
    expires_at: datetime
    revoked_at: datetime | None
    last_used_at: datetime | None
    created_by: UUID | None


class PortalTokenCreate(BaseModel):
    expires_at: datetime | None = Field(
        default=None, description="UTC expiry; defaults to 14 days, at most "
                                  "PORTAL_TOKEN_MAX_DAYS (30) days ahead")


class PortalTokenIssued(PortalTokenResponse):
    token: str = Field(description="Shown once; only its hash is stored")
    url: str


class PortalOrganization(BaseModel):
    name: str


class PortalPaymentEntry(BaseModel):
    amount_paise: int
    method: Literal["razorpay", "bank", "upi", "cash", "cheque"]
    paid_at: datetime


class PortalInvoiceResponse(BaseModel):
    id: UUID
    number: str
    issue_date: date | None
    due_date: date | None
    status: Literal["issued", "void"]
    payment_status: Literal["unpaid", "partially_paid", "paid"]
    dispute_status: Literal["none", "open", "reviewing", "resolved", "rejected"]
    is_overdue: bool
    subtotal_paise: int
    discount_paise: int
    tax_paise: int
    total_paise: int
    paid_paise: int
    outstanding_paise: int
    currency: Literal["INR"] = "INR"
    organization: PortalOrganization
    customer_name: str
    active_agreement_id: UUID | None = Field(
        default=None, description="Active payment agreement; while set, pay via instalment links")


class PortalInvoiceDetailResponse(PortalInvoiceResponse):
    items: list[InvoiceItemResponse]
    payments: list[PortalPaymentEntry]


class PaymentCreate(Money):
    customer_id: UUID | None = None
    method: Literal["razorpay", "bank", "upi", "cash", "cheque"]
    external_reference: str | None = Field(default=None, max_length=150)


class PaymentResponse(Response):
    organization_id: UUID
    customer_id: UUID | None
    amount_paise: int = Field(gt=0)
    status: Literal["pending", "confirmed", "failed", "refunded", "cancelled"]
    method: Literal["razorpay", "bank", "upi", "cash", "cheque"]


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
    organization_id: UUID | None
    actor_id: UUID | None
    action: str
    entity_type: str
    entity_id: UUID
    before: dict | None
    after: dict | None


class Page[T](BaseModel):
    items: list[T]
    next_cursor: str | None = None
