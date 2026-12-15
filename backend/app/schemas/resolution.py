"""Phase 4 contracts: resolution centre, negotiation, instalments, notifications.

All money fields are integer INR paise. Dates are YYYY-MM-DD, times ISO 8601 with timezone.
"""

from datetime import date, datetime
from typing import Literal
from uuid import UUID

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    computed_field,
    model_validator,
)

from app.schemas.business import Page  # noqa: F401  re-exported {items,next_cursor} envelope

DisputeCategory = Literal["general", "incorrect_amount", "incomplete_delivery", "quality_issue",
                          "missing_documents", "approval_delay", "expected_payment_date"]
DisputeStatus = Literal["open", "reviewing", "awaiting_customer", "resolved", "rejected"]
Priority = Literal["low", "medium", "high", "urgent"]
AgreementKind = Literal["extension", "instalment", "commitment", "early_discount"]
AgreementStatus = Literal["proposed", "accepted", "rejected", "cancelled", "countered", "expired",
                          "replaced", "completed"]
Decision = Literal["pending", "accepted", "rejected"]
InstalmentStatus = Literal["pending", "partially_paid", "paid", "missed", "cancelled"]
NotificationCategory = Literal["invoice_upcoming", "invoice_overdue", "instalment_upcoming",
                               "instalment_missed", "commitment_missed", "offer_expiring",
                               "dispute_update", "negotiation_update"]


class ORM(BaseModel):
    model_config = ConfigDict(from_attributes=True)


# Resolution centre ---------------------------------------------------------------------------

class ResolutionRequestCreate(BaseModel):
    """Backward compatible with the v1 `{reason}` dispute body; category defaults to general."""
    reason: str = Field(min_length=1, max_length=5000)
    category: DisputeCategory = "general"
    disputed_amount_paise: int | None = Field(default=None, gt=0)
    expected_payment_date: date | None = None


class DisputeResponse(ORM):
    id: UUID
    created_at: datetime
    invoice_id: UUID
    customer_id: UUID
    reason: str
    status: DisputeStatus
    category: DisputeCategory
    priority: Priority
    raised_by_type: Literal["customer", "staff"]
    disputed_amount_paise: int | None
    expected_payment_date: date | None
    resolution_reason: str | None
    resolved_at: datetime | None
    last_activity_at: datetime | None


class StaffDisputeResponse(DisputeResponse):
    organization_id: UUID
    assigned_to: UUID | None
    assigned_at: datetime | None
    resolved_by: UUID | None


class DisputeMessageCreate(BaseModel):
    body: str = Field(min_length=1, max_length=5000)


class DisputeMessageResponse(ORM):
    id: UUID
    created_at: datetime
    dispute_id: UUID
    sender_type: Literal["customer", "staff", "system"]
    body: str
    document_id: UUID | None


class StaffDisputeMessageResponse(DisputeMessageResponse):
    author_user_id: UUID | None


class DocumentRequestCreate(BaseModel):
    description: str = Field(min_length=1, max_length=500)
    due_date: date | None = None


class DocumentRequestReview(BaseModel):
    decision: Literal["accepted", "rejected"]
    note: str | None = Field(default=None, max_length=500)


class DocumentRequestResponse(ORM):
    id: UUID
    created_at: datetime
    dispute_id: UUID
    description: str
    direction: Literal["to_customer", "to_business"]
    status: Literal["open", "submitted", "accepted", "rejected"]
    document_id: UUID | None
    due_date: date | None
    fulfilled_at: datetime | None
    reviewed_at: datetime | None
    review_note: str | None


# Every stored document type (app.models.business.DOCUMENT_TYPES).
DocumentType = Literal["invoice", "purchase_order", "delivery_receipt", "credit_note",
                       "payment_receipt", "bank_statement", "dispute_evidence", "other"]
# Types accepted by the general document upload routes. Bank statements are imported through
# the reconciliation routes and dispute evidence through the dispute routes.
UploadDocumentType = Literal["invoice", "purchase_order", "delivery_receipt", "credit_note",
                             "payment_receipt", "other"]
DisputeDocumentType = Literal["dispute_evidence", "invoice", "purchase_order",
                              "delivery_receipt", "credit_note", "payment_receipt", "other"]


class DocumentResponse(ORM):
    """Document metadata. File bytes are never part of JSON responses; fetch them from the
    `/content` (inline view) or `/download` (attachment) routes."""
    id: UUID
    created_at: datetime
    invoice_id: UUID | None
    payment_id: UUID | None = None
    dispute_id: UUID | None = None
    document_type: DocumentType = "other"
    filename: str
    content_type: str
    sha256: str
    size_bytes: int | None
    source: Literal["staff", "customer"]

    @computed_field
    @property
    def uploaded_at(self) -> datetime:
        return self.created_at


class StaffDocumentResponse(DocumentResponse):
    organization_id: UUID
    uploaded_by: UUID | None


class DocumentUploadResponse(BaseModel):
    document: DocumentResponse
    message: DisputeMessageResponse


class DisputeDetail(BaseModel):
    dispute: DisputeResponse
    messages: list[DisputeMessageResponse]
    document_requests: list[DocumentRequestResponse]
    documents: list[DocumentResponse]


class StaffDisputeDetail(DisputeDetail):
    dispute: StaffDisputeResponse
    messages: list[StaffDisputeMessageResponse]
    documents: list[StaffDocumentResponse]


class StaffDocumentUploadResponse(BaseModel):
    document: StaffDocumentResponse
    message: StaffDisputeMessageResponse


class DisputeAssignment(BaseModel):
    assigned_to: UUID | None = None
    priority: Priority | None = None


class InformationRequest(BaseModel):
    body: str = Field(min_length=1, max_length=5000)


class DisputeResolution(BaseModel):
    resolution: Literal["resolved", "rejected"]
    reason: str = Field(min_length=1, max_length=5000)


# Negotiation ---------------------------------------------------------------------------------

class InstalmentInput(BaseModel):
    due_date: date
    amount_paise: int = Field(gt=0)
    currency: Literal["INR"] = "INR"


class ProposalCreate(BaseModel):
    """Proposal or counteroffer terms.

    - extension: `proposed_due_date`
    - instalment: `instalments` list, or `instalment_count` + `first_due_date` (+ `frequency`)
    - commitment: `proposed_due_date` and optional `amount_paise` (defaults to full balance)
    - early_discount (business only): `discount_paise`, `discount_deadline`
    `kind` may be omitted for the v1 portal body: instalments imply `instalment`, else
    `extension`.
    """
    kind: AgreementKind | None = None
    proposed_due_date: date | None = None
    amount_paise: int | None = Field(default=None, gt=0)
    instalments: list[InstalmentInput] | None = Field(default=None, max_length=36)
    instalment_count: int | None = Field(default=None, ge=2, le=36)
    first_due_date: date | None = None
    frequency: Literal["weekly", "fortnightly", "monthly"] = "monthly"
    discount_paise: int | None = Field(default=None, gt=0)
    discount_deadline: date | None = None
    expires_at: AwareDatetime | None = None
    note: str | None = Field(default=None, max_length=2000)
    replaces_agreement_id: UUID | None = None

    @model_validator(mode="after")
    def infer_kind(self) -> "ProposalCreate":
        if self.kind is None:
            self.kind = "instalment" if (self.instalments or self.instalment_count) \
                else "extension"
        return self


class ReasonBody(BaseModel):
    reason: str = Field(min_length=1, max_length=2000)


class InstalmentResponse(ORM):
    id: UUID
    created_at: datetime
    agreement_id: UUID
    invoice_id: UUID
    sequence: int
    due_date: date
    amount_paise: int
    paid_paise: int
    remaining_paise: int
    status: InstalmentStatus
    paid_at: datetime | None
    missed_at: datetime | None
    currency: Literal["INR"] = "INR"

    @model_validator(mode="before")
    @classmethod
    def remaining(cls, data):
        if not isinstance(data, dict):
            data = {key: getattr(data, key) for key in (
                "id", "created_at", "agreement_id", "invoice_id", "sequence", "due_date",
                "amount_paise", "paid_paise", "status", "paid_at", "missed_at")}
        data["remaining_paise"] = data["amount_paise"] - data["paid_paise"]
        return data


class AgreementResponse(ORM):
    id: UUID
    created_at: datetime
    invoice_id: UUID
    status: AgreementStatus
    kind: AgreementKind
    proposed_by_type: Literal["customer", "business"]
    previous_agreement_id: UUID | None
    replaces_agreement_id: UUID | None
    proposed_due_date: date | None
    payable_paise: int | None
    amount_paise: int | None
    discount_paise: int | None
    discount_deadline: date | None
    eligibility: dict | None
    proposed_schedule: list[InstalmentInput] | None
    expires_at: datetime | None
    note: str | None
    customer_decision: Decision
    business_decision: Decision
    customer_decided_at: datetime | None
    business_decided_at: datetime | None
    decision_reason: str | None
    accepted_at: datetime | None
    cancelled_at: datetime | None
    cancel_reason: str | None
    completed_at: datetime | None
    currency: Literal["INR"] = "INR"


class StaffAgreementResponse(AgreementResponse):
    organization_id: UUID
    proposed_by_user_id: UUID | None
    approved_by: UUID | None
    cancelled_by: UUID | None


class NegotiationEvent(BaseModel):
    at: datetime
    action: str
    agreement_id: UUID
    actor_type: str
    status: str | None


class AgreementDetail(BaseModel):
    agreement: AgreementResponse
    instalments: list[InstalmentResponse]
    history: list[AgreementResponse]
    events: list[NegotiationEvent]


class StaffAgreementDetail(AgreementDetail):
    agreement: StaffAgreementResponse
    history: list[StaffAgreementResponse]




# Portal --------------------------------------------------------------------------------------







class ResolutionInvoiceSummary(ORM):
    id: UUID
    created_at: datetime
    number: str
    due_date: date | None
    status: Literal["issued", "void"]
    total_paise: int
    outstanding_paise: int
    currency: Literal["INR"] = "INR"
    active_agreement_id: UUID | None = None


class ResolutionHistory(BaseModel):
    invoice: ResolutionInvoiceSummary
    disputes: list[DisputeDetail]
    agreements: list[AgreementResponse]
    instalments: list[InstalmentResponse]


# Notifications -------------------------------------------------------------------------------

class NotificationResponse(ORM):
    id: UUID
    created_at: datetime
    category: NotificationCategory
    title: str
    body: str
    entity_type: str | None
    entity_id: UUID | None
    read_at: datetime | None
    recipient_type: Literal["user", "customer", "organization"]


class PreferenceItem(BaseModel):
    category: NotificationCategory
    in_app: bool = True
    email: bool = False


class PreferenceUpdate(BaseModel):
    preferences: list[PreferenceItem] = Field(min_length=1, max_length=8)


class PreferenceList(BaseModel):
    preferences: list[PreferenceItem]
