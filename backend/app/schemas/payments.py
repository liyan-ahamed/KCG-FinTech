"""Phase 3 payment contracts. Money is integer INR paise; clients never send amounts."""

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict

LinkStatus = Literal["created", "partially_paid", "paid", "cancel_pending", "cancelled", "expired"]


class PaymentLinkRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")  # rejects client-supplied amounts
    accept_partial: bool = True


class PaymentLinkOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    invoice_id: UUID
    purpose: Literal["invoice", "instalment"] = "invoice"
    instalment_id: UUID | None = None
    provider_link_id: str
    url: str
    status: LinkStatus
    amount_paise: int
    amount_paid_paise: int
    accept_partial: bool
    expire_by: datetime | None
    status_reason: str | None
    created_at: datetime
    currency: Literal["INR"] = "INR"


class PaymentLinkResult(BaseModel):
    link: PaymentLinkOut
    created: bool


class PortalPaymentLinkOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    purpose: Literal["invoice", "instalment"] = "invoice"
    instalment_id: UUID | None = None
    url: str
    status: LinkStatus
    amount_paise: int
    amount_paid_paise: int
    accept_partial: bool
    expire_by: datetime | None
    currency: Literal["INR"] = "INR"


class BalanceOut(BaseModel):
    invoice_id: UUID
    invoice_number: str
    status: str
    total_paise: int
    approved_adjustments_paise: int
    allocated_paise: int
    outstanding_paise: int
    payment_status: Literal["draft", "void", "unpaid", "partially_paid", "paid"]
    currency: Literal["INR"] = "INR"


class AllocationOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    invoice_id: UUID
    amount_paise: int
    status: Literal["active", "reversed"]
    created_at: datetime


class PaymentOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    customer_id: UUID | None
    amount_paise: int
    refunded_paise: int
    unapplied_paise: int
    status: Literal["pending", "confirmed", "failed", "refunded", "cancelled"]
    method: str
    method_detail: str | None
    provider: str | None
    provider_payment_id: str | None
    payment_link_id: UUID | None
    captured_at: datetime | None
    verification_source: str | None
    settlement_status: Literal["not_applicable", "unsettled", "settled"]
    counts_as_bank_cash: bool
    counts_as_physical_cash: bool = False
    requires_review: bool
    review_reason: str | None
    allocations: list[AllocationOut]
    created_at: datetime
    currency: Literal["INR"] = "INR"


class PaymentPage(BaseModel):
    items: list[PaymentOut]
    next_cursor: str | None


class PortalPaymentOut(BaseModel):
    id: UUID
    amount_paise: int
    allocated_to_invoice_paise: int
    refunded_paise: int
    status: Literal["confirmed", "refunded"]
    method: str
    method_detail: str | None
    transaction_reference: str | None
    captured_at: datetime | None
    receipt_id: UUID | None
    currency: Literal["INR"] = "INR"


class ReceiptOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    payment_id: UUID
    receipt_number: str
    snapshot: dict
    created_at: datetime


class PaymentOptionsOut(BaseModel):
    invoice_id: UUID
    outstanding_paise: int
    payable: bool
    reason: str | None
    provider: Literal["razorpay"] = "razorpay"
    full_payment_paise: int
    partial_payments_allowed: bool
    minimum_partial_paise: int | None
    active_link: PortalPaymentLinkOut | None
    currency: Literal["INR"] = "INR"
    note: str = ("Payment confirmation is taken only from verified Razorpay events, never from "
                 "the browser redirect.")


class PaymentStatusOut(BaseModel):
    invoice_id: UUID
    payment_status: str
    outstanding_paise: int
    last_verified_payment_at: datetime | None
    note: str = ("Only payments verified from Razorpay events are shown; a redirect or "
                 "on-screen success message is not proof of payment.")


class WebhookEventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: UUID
    provider: str
    provider_event_id: str
    event_type: str | None
    provider_payment_id: str | None
    status: str
    error: str | None
    processed_at: datetime | None
    created_at: datetime


class SyncResult(BaseModel):
    webhook_event_id: UUID | None
    duplicate: bool
    processing: str


class Page(BaseModel):
    items: list
    next_cursor: str | None = None
