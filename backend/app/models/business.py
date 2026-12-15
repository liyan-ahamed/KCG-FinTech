"""CashBridge business tables. Amounts are integer INR paise."""

from datetime import UTC, datetime
from uuid import UUID, uuid4

from sqlalchemy import (
    JSON,
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    Uuid,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.db.base import Base


def now_utc() -> datetime:
    return datetime.now(UTC)


class Record(Base):
    __abstract__ = True
    id: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc)
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc,
                                                  onupdate=now_utc)


class TenantRecord(Record):
    __abstract__ = True
    organization_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("organizations.id"), index=True)


class User(Record):
    __tablename__ = "users"
    email: Mapped[str] = mapped_column(String(320), unique=True)
    password_hash: Mapped[str] = mapped_column(String(255))
    full_name: Mapped[str] = mapped_column(String(160))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True)


class Organization(Record):
    __tablename__ = "organizations"
    name: Mapped[str] = mapped_column(String(200))
    slug: Mapped[str] = mapped_column(String(100), unique=True)
    is_demo: Mapped[bool] = mapped_column(Boolean, default=False)


class Membership(TenantRecord):
    __tablename__ = "organization_memberships"
    user_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("users.id"))
    role: Mapped[str] = mapped_column(String(30))
    is_active: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    __table_args__ = (UniqueConstraint("organization_id", "user_id"),
                      CheckConstraint("role IN ('owner','admin','accountant','staff','auditor')",
                                      name="ck_membership_role"),)


class RefreshToken(Record):
    __tablename__ = "refresh_tokens"
    user_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("users.id"), index=True)
    token_hash: Mapped[str] = mapped_column(String(128), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    family_id: Mapped[UUID | None] = mapped_column(Uuid, index=True)
    replaced_by_id: Mapped[UUID | None] = mapped_column(Uuid)


class Customer(TenantRecord):
    __tablename__ = "customers"
    name: Mapped[str] = mapped_column(String(200))
    email: Mapped[str | None] = mapped_column(String(320))
    phone: Mapped[str | None] = mapped_column(String(30))
    external_ref: Mapped[str | None] = mapped_column(String(100))
    address: Mapped[str | None] = mapped_column(String(500))
    gstin: Mapped[str | None] = mapped_column(String(15))
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (UniqueConstraint("organization_id", "id"),
                      UniqueConstraint("organization_id", "external_ref"),)


class Supplier(TenantRecord):
    __tablename__ = "suppliers"
    name: Mapped[str] = mapped_column(String(200))
    email: Mapped[str | None] = mapped_column(String(320))
    phone: Mapped[str | None] = mapped_column(String(30))
    external_ref: Mapped[str | None] = mapped_column(String(100))
    address: Mapped[str | None] = mapped_column(String(500))
    gstin: Mapped[str | None] = mapped_column(String(15))
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (UniqueConstraint("organization_id", "id"),
                      UniqueConstraint("organization_id", "external_ref"),)


class Invoice(TenantRecord):
    __tablename__ = "invoices"
    kind: Mapped[str] = mapped_column(String(20), default="receivable",
                                      server_default=text("'receivable'"))
    customer_id: Mapped[UUID | None] = mapped_column(Uuid)
    supplier_id: Mapped[UUID | None] = mapped_column(Uuid)
    number: Mapped[str] = mapped_column(String(80))
    issue_date: Mapped[datetime | None] = mapped_column(Date)
    issued_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    due_date: Mapped[datetime | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(20), default="draft")
    subtotal_paise: Mapped[int] = mapped_column(BigInteger, default=0, server_default=text("0"))
    discount_paise: Mapped[int] = mapped_column(BigInteger, default=0, server_default=text("0"))
    tax_paise: Mapped[int] = mapped_column(BigInteger, default=0, server_default=text("0"))
    total_paise: Mapped[int] = mapped_column(BigInteger)
    currency: Mapped[str] = mapped_column(String(3), default="INR")
    notes: Mapped[str | None] = mapped_column(String(2000))
    voided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    void_reason: Mapped[str | None] = mapped_column(String(500))
    __table_args__ = (ForeignKeyConstraint(["organization_id", "customer_id"],
                                           ["customers.organization_id", "customers.id"]),
                      ForeignKeyConstraint(["organization_id", "supplier_id"],
                                           ["suppliers.organization_id", "suppliers.id"],
                                           name="fk_invoices_org_supplier"),
                      UniqueConstraint("organization_id", "id"),
                      UniqueConstraint("organization_id", "number"),
                      CheckConstraint("total_paise >= 0"),
                      CheckConstraint("subtotal_paise >= 0 AND discount_paise >= 0 "
                                      "AND tax_paise >= 0", name="ck_invoice_amounts"),
                      CheckConstraint("(kind = 'receivable' AND customer_id IS NOT NULL "
                                      "AND supplier_id IS NULL) OR (kind = 'payable' "
                                      "AND supplier_id IS NOT NULL AND customer_id IS NULL)",
                                      name="ck_invoice_kind_party"),
                      CheckConstraint("currency = 'INR'"),
                      CheckConstraint("status IN ('draft','issued','void')"),)


class InvoiceItem(TenantRecord):
    __tablename__ = "invoice_items"
    invoice_id: Mapped[UUID] = mapped_column(Uuid)
    description: Mapped[str] = mapped_column(String(500))
    quantity: Mapped[int] = mapped_column(Integer)
    unit_price_paise: Mapped[int] = mapped_column(BigInteger)
    discount_paise: Mapped[int] = mapped_column(BigInteger, default=0, server_default=text("0"))
    tax_rate_bps: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    tax_paise: Mapped[int] = mapped_column(BigInteger, default=0, server_default=text("0"))
    line_total_paise: Mapped[int] = mapped_column(BigInteger, default=0, server_default=text("0"))
    position: Mapped[int] = mapped_column(Integer, default=0, server_default=text("0"))
    __table_args__ = (ForeignKeyConstraint(["organization_id", "invoice_id"],
                                           ["invoices.organization_id", "invoices.id"]),
                      CheckConstraint("quantity > 0 AND unit_price_paise >= 0"),
                      CheckConstraint("discount_paise >= 0 AND tax_paise >= 0 "
                                      "AND line_total_paise >= 0 AND tax_rate_bps >= 0 "
                                      "AND tax_rate_bps <= 10000", name="ck_invoice_item_amounts"),
                      Index("ix_invoice_items_invoice", "organization_id", "invoice_id"),)


class FinancialDocument(TenantRecord):
    __tablename__ = "financial_documents"
    invoice_id: Mapped[UUID | None] = mapped_column(Uuid)
    storage_key: Mapped[str] = mapped_column(String(500))
    filename: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(100))
    sha256: Mapped[str] = mapped_column(String(64))
    uploaded_by: Mapped[UUID | None] = mapped_column(Uuid, ForeignKey("users.id"))
    __table_args__ = (UniqueConstraint("organization_id", "id"),
                      ForeignKeyConstraint(["organization_id", "invoice_id"],
                                           ["invoices.organization_id", "invoices.id"]),)


class PortalToken(TenantRecord):
    __tablename__ = "portal_tokens"
    customer_id: Mapped[UUID] = mapped_column(Uuid)
    # Optional: scope a portal token to a single invoice; otherwise the customer's invoices.
    invoice_id: Mapped[UUID | None] = mapped_column(Uuid)
    token_hash: Mapped[str] = mapped_column(String(128), unique=True)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[UUID | None] = mapped_column(Uuid, ForeignKey("users.id",
                                                    name="fk_portal_tokens_created_by"))
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (ForeignKeyConstraint(["organization_id", "customer_id"],
                                           ["customers.organization_id", "customers.id"]),
                      ForeignKeyConstraint(["organization_id", "invoice_id"],
                                           ["invoices.organization_id", "invoices.id"],
                                           name="fk_portal_tokens_org_invoice"),)


class Payment(TenantRecord):
    __tablename__ = "payments"
    customer_id: Mapped[UUID | None] = mapped_column(Uuid)
    amount_paise: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(20), default="pending")
    method: Mapped[str] = mapped_column(String(20))
    provider: Mapped[str | None] = mapped_column(String(30))
    provider_payment_id: Mapped[str | None] = mapped_column(String(150))
    external_reference: Mapped[str | None] = mapped_column(String(150))
    approved_by: Mapped[UUID | None] = mapped_column(Uuid, ForeignKey("users.id"))
    # Phase 3 provider details. Captured Razorpay funds are not bank cash until settled.
    payment_link_id: Mapped[UUID | None] = mapped_column(Uuid)
    provider_order_id: Mapped[str | None] = mapped_column(String(150))
    method_detail: Mapped[str | None] = mapped_column(String(30))
    captured_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    refunded_paise: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    requires_review: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    review_reason: Mapped[str | None] = mapped_column(String(300))
    settlement_status: Mapped[str] = mapped_column(String(20), default="not_applicable",
                                                   server_default="not_applicable")
    settled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    verification_source: Mapped[str | None] = mapped_column(String(30))
    __table_args__ = (ForeignKeyConstraint(["organization_id", "customer_id"],
                                           ["customers.organization_id", "customers.id"]),
                      ForeignKeyConstraint(["organization_id", "payment_link_id"],
                                           ["razorpay_payment_links.organization_id",
                                            "razorpay_payment_links.id"],
                                           name="fk_payments_org_payment_link"),
                      UniqueConstraint("organization_id", "id"),
                      UniqueConstraint("provider", "provider_payment_id"),
                      UniqueConstraint("organization_id", "method", "external_reference"),
                      CheckConstraint("amount_paise > 0"),
                      CheckConstraint("refunded_paise >= 0 AND refunded_paise <= amount_paise",
                                      name="ck_payments_refunded_range"),
                      CheckConstraint("settlement_status IN ('not_applicable','unsettled','settled')",
                                      name="ck_payments_settlement_status"),
                      CheckConstraint("status IN ('pending','confirmed','failed','refunded')"),
                      CheckConstraint("method IN ('razorpay','bank','upi','cash')"),)


class PaymentAllocation(TenantRecord):
    __tablename__ = "payment_allocations"
    payment_id: Mapped[UUID] = mapped_column(Uuid)
    invoice_id: Mapped[UUID] = mapped_column(Uuid)
    amount_paise: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(20), default="active")
    __table_args__ = (ForeignKeyConstraint(["organization_id", "payment_id"],
                                           ["payments.organization_id", "payments.id"]),
                      ForeignKeyConstraint(["organization_id", "invoice_id"],
                                           ["invoices.organization_id", "invoices.id"]),
                      CheckConstraint("amount_paise > 0"),
                      CheckConstraint("status IN ('active','reversed')"),
                      Index("ix_allocations_invoice_status", "invoice_id", "status"),)


class FinancialAdjustment(TenantRecord):
    __tablename__ = "financial_adjustments"
    invoice_id: Mapped[UUID] = mapped_column(Uuid)
    amount_paise: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(20), default="proposed")
    reason: Mapped[str] = mapped_column(String(500))
    approved_by: Mapped[UUID | None] = mapped_column(Uuid, ForeignKey("users.id"))
    __table_args__ = (ForeignKeyConstraint(["organization_id", "invoice_id"],
                                           ["invoices.organization_id", "invoices.id"]),
                      CheckConstraint("status IN ('proposed','approved','rejected','reversed')"),
                      CheckConstraint("amount_paise <> 0"),)


ACTIVE_LINK_STATUSES = ("created", "partially_paid")


class RazorpayPaymentLink(TenantRecord):
    __tablename__ = "razorpay_payment_links"
    invoice_id: Mapped[UUID] = mapped_column(Uuid)
    provider_link_id: Mapped[str] = mapped_column(String(150), unique=True)
    url: Mapped[str] = mapped_column(String(1000))
    status: Mapped[str] = mapped_column(String(30))
    amount_paise: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    amount_paid_paise: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    accept_partial: Mapped[bool] = mapped_column(Boolean, default=True, server_default="true")
    reference_id: Mapped[str | None] = mapped_column(String(40))
    provider_order_id: Mapped[str | None] = mapped_column(String(150), index=True)
    expire_by: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status_reason: Mapped[str | None] = mapped_column(String(200))
    last_synced_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (ForeignKeyConstraint(["organization_id", "invoice_id"],
                                           ["invoices.organization_id", "invoices.id"]),
                      UniqueConstraint("organization_id", "id", name="uq_payment_links_org_id"),
                      UniqueConstraint("reference_id", name="uq_payment_links_reference_id"),
                      CheckConstraint("amount_paise >= 0 AND amount_paid_paise >= 0",
                                      name="ck_payment_links_amounts"),
                      CheckConstraint("status IN ('created','partially_paid','paid',"
                                      "'cancel_pending','cancelled','expired')",
                                      name="ck_payment_links_status"),
                      # At most one active link per invoice prevents duplicate live links.
                      Index("uq_payment_links_one_active", "invoice_id", unique=True,
                            postgresql_where=text("status IN ('created','partially_paid')")),)


class WebhookEvent(Record):
    __tablename__ = "webhook_events"
    provider: Mapped[str] = mapped_column(String(30))
    provider_event_id: Mapped[str] = mapped_column(String(150))
    payload: Mapped[dict] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(20), default="received")
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    event_type: Mapped[str | None] = mapped_column(String(100))
    organization_id: Mapped[UUID | None] = mapped_column(Uuid, ForeignKey(
        "organizations.id", name="fk_webhook_events_organization"),
                                                         index=True)
    provider_payment_id: Mapped[str | None] = mapped_column(String(150), index=True)
    error: Mapped[str | None] = mapped_column(String(500))
    __table_args__ = (UniqueConstraint("provider", "provider_event_id"),
                      CheckConstraint("status IN ('received','processed','ignored',"
                                      "'needs_review','superseded','failed')",
                                      name="ck_webhook_events_status"),)


class OutboxEvent(Record):
    __tablename__ = "outbox_events"
    topic: Mapped[str] = mapped_column(String(100))
    aggregate_id: Mapped[UUID] = mapped_column(Uuid)
    payload: Mapped[dict] = mapped_column(JSON)
    status: Mapped[str] = mapped_column(String(20), default="pending")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    max_attempts: Mapped[int] = mapped_column(Integer, default=8, server_default="8")
    next_attempt_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), default=now_utc,
                                                      server_default=func.now())
    processed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(String(500))
    __table_args__ = (Index("ix_outbox_status_created", "status", "created_at"),
                      Index("ix_outbox_status_next_attempt", "status", "next_attempt_at"),
                      CheckConstraint("status IN ('pending','published','processed','dead')",
                                      name="ck_outbox_events_status"),
                      CheckConstraint("attempts >= 0 AND max_attempts > 0",
                                      name="ck_outbox_events_attempts"),)


class PaymentRefund(TenantRecord):
    __tablename__ = "payment_refunds"
    payment_id: Mapped[UUID] = mapped_column(Uuid)
    provider: Mapped[str] = mapped_column(String(30))
    provider_refund_id: Mapped[str] = mapped_column(String(150))
    amount_paise: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(20), default="processed")
    __table_args__ = (ForeignKeyConstraint(["organization_id", "payment_id"],
                                           ["payments.organization_id", "payments.id"]),
                      UniqueConstraint("provider", "provider_refund_id"),
                      CheckConstraint("amount_paise > 0"),
                      CheckConstraint("status IN ('processed')"),)


class PaymentReceipt(TenantRecord):
    __tablename__ = "payment_receipts"
    payment_id: Mapped[UUID] = mapped_column(Uuid, unique=True)
    receipt_number: Mapped[str] = mapped_column(String(40))
    snapshot: Mapped[dict] = mapped_column(JSON)
    __table_args__ = (ForeignKeyConstraint(["organization_id", "payment_id"],
                                           ["payments.organization_id", "payments.id"]),
                      UniqueConstraint("organization_id", "receipt_number"),)


class Dispute(TenantRecord):
    __tablename__ = "disputes"
    invoice_id: Mapped[UUID] = mapped_column(Uuid)
    customer_id: Mapped[UUID] = mapped_column(Uuid)
    status: Mapped[str] = mapped_column(String(20), default="open")
    reason: Mapped[str] = mapped_column(Text)
    __table_args__ = (UniqueConstraint("organization_id", "id"),
                      ForeignKeyConstraint(["organization_id", "invoice_id"],
                                           ["invoices.organization_id", "invoices.id"]),
                      ForeignKeyConstraint(["organization_id", "customer_id"],
                                           ["customers.organization_id", "customers.id"]),
                      CheckConstraint("status IN ('open','reviewing','resolved','rejected')"),)


class DisputeMessage(TenantRecord):
    __tablename__ = "dispute_messages"
    dispute_id: Mapped[UUID] = mapped_column(Uuid)
    sender_type: Mapped[str] = mapped_column(String(20))
    body: Mapped[str] = mapped_column(Text)
    __table_args__ = (ForeignKeyConstraint(["organization_id", "dispute_id"],
                                           ["disputes.organization_id", "disputes.id"]),)


class DocumentRequest(TenantRecord):
    __tablename__ = "document_requests"
    dispute_id: Mapped[UUID] = mapped_column(Uuid)
    description: Mapped[str] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(20), default="open")
    document_id: Mapped[UUID | None] = mapped_column(Uuid)
    __table_args__ = (ForeignKeyConstraint(["organization_id", "dispute_id"],
                                           ["disputes.organization_id", "disputes.id"]),
                      ForeignKeyConstraint(["organization_id", "document_id"],
                                           ["financial_documents.organization_id",
                                            "financial_documents.id"]),
                      CheckConstraint("status IN ('open','submitted','accepted','rejected')"),)


class PaymentAgreement(TenantRecord):
    __tablename__ = "payment_agreements"
    invoice_id: Mapped[UUID] = mapped_column(Uuid)
    status: Mapped[str] = mapped_column(String(20), default="proposed")
    proposed_due_date: Mapped[datetime | None] = mapped_column(Date)
    approved_by: Mapped[UUID | None] = mapped_column(Uuid, ForeignKey("users.id"))
    __table_args__ = (UniqueConstraint("organization_id", "id"),
                      ForeignKeyConstraint(["organization_id", "invoice_id"],
                                           ["invoices.organization_id", "invoices.id"]),
                      CheckConstraint("status IN ('proposed','accepted','rejected','cancelled')"),)


class InstalmentSchedule(TenantRecord):
    __tablename__ = "instalment_schedules"
    agreement_id: Mapped[UUID] = mapped_column(Uuid)
    due_date: Mapped[datetime] = mapped_column(Date)
    amount_paise: Mapped[int] = mapped_column(BigInteger)
    __table_args__ = (ForeignKeyConstraint(["organization_id", "agreement_id"],
                                           ["payment_agreements.organization_id", "payment_agreements.id"]),
                      CheckConstraint("amount_paise > 0"),)


class BankStatementImport(TenantRecord):
    __tablename__ = "bank_statement_imports"
    filename: Mapped[str] = mapped_column(String(255))
    sha256: Mapped[str] = mapped_column(String(64))
    imported_by: Mapped[UUID] = mapped_column(Uuid, ForeignKey("users.id"))
    __table_args__ = (UniqueConstraint("organization_id", "id"),
                      UniqueConstraint("organization_id", "sha256"),)


class BankTransaction(TenantRecord):
    __tablename__ = "bank_transactions"
    import_id: Mapped[UUID] = mapped_column(Uuid)
    external_id: Mapped[str | None] = mapped_column(String(150))
    fingerprint: Mapped[str] = mapped_column(String(64))
    booked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    amount_paise: Mapped[int] = mapped_column(BigInteger)
    reference: Mapped[str | None] = mapped_column(String(300))
    status: Mapped[str] = mapped_column(String(20), default="unmatched")
    __table_args__ = (UniqueConstraint("organization_id", "id"),
                      ForeignKeyConstraint(["organization_id", "import_id"],
                                           ["bank_statement_imports.organization_id",
                                            "bank_statement_imports.id"]),
                      UniqueConstraint("organization_id", "fingerprint"),
                      UniqueConstraint("organization_id", "external_id"),
                      CheckConstraint("amount_paise <> 0"),
                      CheckConstraint("status IN ('unmatched','recommended','confirmed','ignored')"),)


class ReconciliationRecommendation(TenantRecord):
    __tablename__ = "reconciliation_recommendations"
    transaction_id: Mapped[UUID] = mapped_column(Uuid)
    candidate_invoice_ids: Mapped[list] = mapped_column(JSON)
    scores: Mapped[dict] = mapped_column(JSON)
    factors: Mapped[dict] = mapped_column(JSON)
    model_version: Mapped[str] = mapped_column(String(100))
    requires_review: Mapped[bool] = mapped_column(Boolean, default=True)
    __table_args__ = (UniqueConstraint("organization_id", "id"),
                      ForeignKeyConstraint(["organization_id", "transaction_id"],
                                           ["bank_transactions.organization_id",
                                            "bank_transactions.id"]),)


class ReconciliationDecision(TenantRecord):
    __tablename__ = "reconciliation_decisions"
    transaction_id: Mapped[UUID] = mapped_column(Uuid)
    recommendation_id: Mapped[UUID | None] = mapped_column(Uuid)
    payment_id: Mapped[UUID | None] = mapped_column(Uuid)
    actor_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("users.id"))
    action: Mapped[str] = mapped_column(String(20))
    reason: Mapped[str | None] = mapped_column(String(500))
    __table_args__ = (ForeignKeyConstraint(["organization_id", "transaction_id"],
                                           ["bank_transactions.organization_id",
                                            "bank_transactions.id"]),
                      ForeignKeyConstraint(["organization_id", "recommendation_id"],
                                           ["reconciliation_recommendations.organization_id",
                                            "reconciliation_recommendations.id"]),
                      ForeignKeyConstraint(["organization_id", "payment_id"],
                                           ["payments.organization_id", "payments.id"]),
                      CheckConstraint("action IN ('confirmed','corrected','rejected')"),)


class FinancialObligation(TenantRecord):
    __tablename__ = "financial_obligations"
    supplier_id: Mapped[UUID | None] = mapped_column(Uuid)
    description: Mapped[str] = mapped_column(String(500))
    due_date: Mapped[datetime] = mapped_column(Date)
    amount_paise: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(20), default="planned")
    __table_args__ = (ForeignKeyConstraint(["organization_id", "supplier_id"],
                                           ["suppliers.organization_id", "suppliers.id"]),
                      CheckConstraint("amount_paise > 0"),
                      CheckConstraint("status IN ('planned','paid','cancelled')"),)


class CashLedgerEntry(TenantRecord):
    __tablename__ = "cash_ledger"
    amount_paise: Mapped[int] = mapped_column(BigInteger)
    source_type: Mapped[str] = mapped_column(String(40))
    source_id: Mapped[UUID] = mapped_column(Uuid)
    description: Mapped[str] = mapped_column(String(500))
    __table_args__ = (UniqueConstraint("organization_id", "source_type", "source_id"),
                      CheckConstraint("amount_paise <> 0"),)


class FinancingRequest(TenantRecord):
    __tablename__ = "financing_requests"
    invoice_id: Mapped[UUID] = mapped_column(Uuid)
    requested_paise: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(20), default="draft")
    __table_args__ = (UniqueConstraint("organization_id", "id"),
                      ForeignKeyConstraint(["organization_id", "invoice_id"],
                                           ["invoices.organization_id", "invoices.id"]),
                      CheckConstraint("requested_paise > 0"),
                      CheckConstraint("status IN ('draft','simulated','cancelled')"),)


class FinancingOffer(TenantRecord):
    __tablename__ = "simulated_financing_offers"
    request_id: Mapped[UUID] = mapped_column(Uuid)
    advance_paise: Mapped[int] = mapped_column(BigInteger)
    fee_paise: Mapped[int] = mapped_column(BigInteger)
    repayment_paise: Mapped[int] = mapped_column(BigInteger)
    __table_args__ = (ForeignKeyConstraint(["organization_id", "request_id"],
                                           ["financing_requests.organization_id",
                                            "financing_requests.id"]),
                      CheckConstraint("advance_paise > 0 AND fee_paise >= 0 AND repayment_paise > 0"),)


class AuditLog(Record):
    __tablename__ = "audit_logs"
    # Nullable: authentication events (register, login) happen outside any organization.
    organization_id: Mapped[UUID | None] = mapped_column(Uuid, ForeignKey("organizations.id"),
                                                         index=True)
    actor_id: Mapped[UUID | None] = mapped_column(Uuid, ForeignKey("users.id"))
    action: Mapped[str] = mapped_column(String(100))
    entity_type: Mapped[str] = mapped_column(String(100))
    entity_id: Mapped[UUID] = mapped_column(Uuid)
    before: Mapped[dict | None] = mapped_column(JSON)
    after: Mapped[dict | None] = mapped_column(JSON)
    __table_args__ = (Index("ix_audit_entity", "organization_id", "entity_type", "entity_id"),)
