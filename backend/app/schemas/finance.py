"""Phase 6 request and response schemas. Money is integer INR paise."""

from datetime import date, datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

ObligationCategory = Literal["salary", "rent", "supplier", "utility", "loan_repayment", "tax",
                             "other"]
Recurrence = Literal["none", "weekly", "monthly"]
Scenario = Literal["conservative", "expected", "optimistic"]
Paise = Annotated[int, Field(gt=0, le=10**15)]


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# Cash balances ------------------------------------------------------------------------------

class CashBalanceCreate(BaseModel):
    kind: Literal["bank", "physical_cash"]
    account_label: str = Field(min_length=1, max_length=100)
    balance_paise: int = Field(ge=-(10**15), le=10**15)
    as_of: datetime
    source: Literal["bank_statement", "manual_entry", "cash_count"]
    statement_import_id: UUID | None = None
    note: str | None = Field(default=None, max_length=500)

    @model_validator(mode="after")
    def consistent(self):
        if self.as_of.tzinfo is None:
            raise ValueError("as_of must include a timezone")
        if self.kind == "bank" and self.source == "cash_count":
            raise ValueError("Bank balances come from a bank statement or a manual entry")
        if self.kind == "physical_cash" and self.source == "bank_statement":
            raise ValueError("Physical cash comes from a cash count or a manual entry")
        if self.kind == "physical_cash" and self.balance_paise < 0:
            raise ValueError("Physical cash cannot be negative")
        if self.statement_import_id and self.source != "bank_statement":
            raise ValueError("statement_import_id requires source bank_statement")
        return self


class CashBalanceResponse(ORM):
    id: UUID
    kind: str
    account_label: str
    balance_paise: int
    as_of: datetime
    source: str
    statement_import_id: UUID | None
    recorded_by: UUID | None
    note: str | None
    created_at: datetime


# Obligations --------------------------------------------------------------------------------

class ObligationFields(BaseModel):
    description: str = Field(min_length=1, max_length=500)
    due_date: date
    amount_paise: Paise
    category: ObligationCategory = "other"
    supplier_id: UUID | None = None
    reference: str | None = Field(default=None, min_length=1, max_length=100)
    recurrence: Recurrence = "none"
    recurrence_end_date: date | None = None
    is_deferrable: bool = False
    max_deferral_days: int = Field(default=0, ge=0, le=180)
    notes: str | None = Field(default=None, max_length=1000)


class ObligationCreate(ObligationFields):
    invoice_id: UUID | None = None
    confirm_not_duplicate: bool = False


class ObligationUpdate(BaseModel):
    description: str | None = Field(default=None, min_length=1, max_length=500)
    due_date: date | None = None
    amount_paise: Paise | None = None
    category: ObligationCategory | None = None
    supplier_id: UUID | None = None
    reference: str | None = Field(default=None, min_length=1, max_length=100)
    recurrence: Recurrence | None = None
    recurrence_end_date: date | None = None
    is_deferrable: bool | None = None
    max_deferral_days: int | None = Field(default=None, ge=0, le=180)
    notes: str | None = Field(default=None, max_length=1000)
    confirm_not_duplicate: bool = False


class ObligationCancel(BaseModel):
    reason: str | None = Field(default=None, max_length=300)


class ObligationResponse(ORM):
    id: UUID
    description: str
    due_date: date
    amount_paise: int
    currency: Literal["INR"] = "INR"
    status: str
    category: str
    supplier_id: UUID | None
    invoice_id: UUID | None
    reference: str | None
    recurrence: str
    recurrence_end_date: date | None
    is_deferrable: bool
    max_deferral_days: int
    notes: str | None
    paid_at: datetime | None
    cancelled_at: datetime | None
    created_by: UUID | None
    created_at: datetime
    updated_at: datetime


class ObligationResult(BaseModel):
    obligation: ObligationResponse
    warnings: list[str] = []


# Financing ----------------------------------------------------------------------------------

class FinancingRequestCreate(BaseModel):
    invoice_id: UUID
    requested_paise: Paise | None = None


class FinancingOfferSelect(BaseModel):
    offer_id: UUID


class FinancingClose(BaseModel):
    reason: str | None = Field(default=None, max_length=300)


class FinancingOfferResponse(ORM):
    id: UUID
    request_id: UUID
    profile_code: str
    profile_label: str
    status: str
    advance_rate_bps: int
    annual_rate_bps: int
    processing_fee_bps: int
    tenor_days: int
    advance_paise: int
    interest_paise: int
    processing_fee_paise: int
    fee_paise: int
    net_disbursal_paise: int
    repayment_paise: int
    effective_annual_cost_bps: int
    assumptions: dict | None
    simulated: Literal[True] = True
    created_at: datetime


class FinancingRequestResponse(ORM):
    id: UUID
    invoice_id: UUID
    requested_paise: int
    status: str
    invoice_outstanding_paise: int
    document_check: dict | None
    eligibility: dict | None
    selected_offer_id: UUID | None
    status_reason: str | None
    created_by: UUID | None
    closed_at: datetime | None
    created_at: datetime
    updated_at: datetime
    simulated: Literal[True] = True


class FinancingComparison(BaseModel):
    lowest_cost_offer_id: UUID | None
    highest_net_disbursal_offer_id: UUID | None
    lowest_effective_rate_offer_id: UUID | None


class FinancingRequestDetail(BaseModel):
    request: FinancingRequestResponse
    invoice_number: str
    current_outstanding_paise: int
    offers: list[FinancingOfferResponse]
    comparison: FinancingComparison
    requires_attention: list[dict]
    simulated: Literal[True] = True
    disclaimer: str


# Simulations --------------------------------------------------------------------------------

class DelayedPayment(BaseModel):
    type: Literal["delayed_customer_payment"]
    invoice_id: UUID | None = None
    customer_id: UUID | None = None
    delay_days: int = Field(ge=1, le=365)

    @model_validator(mode="after")
    def target(self):
        if (self.invoice_id is None) == (self.customer_id is None):
            raise ValueError("Provide exactly one of invoice_id or customer_id")
        return self


class PartialCollection(BaseModel):
    type: Literal["partial_collection"]
    invoice_id: UUID
    amount_paise: Paise | None = None
    percent_bps: int | None = Field(default=None, ge=1, le=10_000)
    date: date
    remainder_date: date | None = None

    @model_validator(mode="after")
    def amount(self):
        if (self.amount_paise is None) == (self.percent_bps is None):
            raise ValueError("Provide exactly one of amount_paise or percent_bps")
        return self


class OneOffOutflow(BaseModel):
    type: Literal["equipment_purchase", "unexpected_expense"]
    amount_paise: Paise
    date: date
    label: str | None = Field(default=None, max_length=200)


class AdditionalEmployee(BaseModel):
    type: Literal["additional_employee"]
    monthly_cost_paise: Paise
    start_date: date
    months: int = Field(default=12, ge=1, le=36)
    label: str | None = Field(default=None, max_length=200)


class EarlyDiscount(BaseModel):
    type: Literal["early_payment_discount"]
    invoice_id: UUID
    discount_bps: int = Field(ge=1, le=2_000)
    pay_by: date


class InvoiceFinancing(BaseModel):
    type: Literal["invoice_financing"]
    invoice_id: UUID
    profile_code: Literal["illustrative_a", "illustrative_b", "illustrative_c"] = \
        "illustrative_b"
    advance_rate_bps: int | None = Field(default=None, ge=1_000, le=9_500)
    annual_rate_bps: int | None = Field(default=None, ge=0, le=6_000)
    processing_fee_bps: int | None = Field(default=None, ge=0, le=500)
    disbursal_date: date | None = None


class RescheduleObligation(BaseModel):
    type: Literal["reschedule_obligation"]
    obligation_id: UUID
    new_date: date
    occurrence_date: date | None = None
    allow_impermissible: bool = False


Adjustment = Annotated[DelayedPayment | PartialCollection | OneOffOutflow | AdditionalEmployee
                       | EarlyDiscount | InvoiceFinancing | RescheduleObligation,
                       Field(discriminator="type")]


class SimulationRequest(BaseModel):
    horizon_days: int = Field(default=30, ge=1, le=180)
    scenario: Scenario = "expected"
    minimum_balance_paise: int = Field(default=0, ge=0, le=10**15)
    adjustments: list[Adjustment] = Field(min_length=1, max_length=50)
