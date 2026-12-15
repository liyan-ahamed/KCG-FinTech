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
    # Phase 5: optional product identifier used by three-way invoice verification.
    product_code: Mapped[str | None] = mapped_column(String(80))
    __table_args__ = (ForeignKeyConstraint(["organization_id", "invoice_id"],
                                           ["invoices.organization_id", "invoices.id"]),
                      CheckConstraint("quantity > 0 AND unit_price_paise >= 0"),
                      CheckConstraint("discount_paise >= 0 AND tax_paise >= 0 "
                                      "AND line_total_paise >= 0 AND tax_rate_bps >= 0 "
                                      "AND tax_rate_bps <= 10000", name="ck_invoice_item_amounts"),
                      Index("ix_invoice_items_invoice", "organization_id", "invoice_id"),)


# Every value financial_documents.document_type may hold: the Phase 5 document intelligence
# types plus evidence attached to a payment-resolution dispute.
DOCUMENT_TYPES = ("invoice", "purchase_order", "delivery_receipt", "credit_note",
                  "payment_receipt", "bank_statement", "dispute_evidence", "other")
MAX_DOCUMENT_BYTES = 5 * 1024 * 1024


class FinancialDocument(TenantRecord):
    """Uploaded supporting document: metadata only. The bytes live in durable shared storage
    (app.integrations.storage; PostgreSQL `document_blobs` by default) under `storage_key`."""
    __tablename__ = "financial_documents"
    invoice_id: Mapped[UUID | None] = mapped_column(Uuid)
    payment_id: Mapped[UUID | None] = mapped_column(Uuid)
    dispute_id: Mapped[UUID | None] = mapped_column(Uuid)
    document_type: Mapped[str] = mapped_column(String(30), default="other",
                                               server_default="other")
    storage_key: Mapped[str] = mapped_column(String(500))
    filename: Mapped[str] = mapped_column(String(255))
    content_type: Mapped[str] = mapped_column(String(100))
    sha256: Mapped[str] = mapped_column(String(64))
    uploaded_by: Mapped[UUID | None] = mapped_column(Uuid, ForeignKey("users.id"))
    source: Mapped[str] = mapped_column(String(20), default="staff", server_default="staff")
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    __table_args__ = (UniqueConstraint("organization_id", "id"),
                      ForeignKeyConstraint(["organization_id", "invoice_id"],
                                           ["invoices.organization_id", "invoices.id"]),
                      ForeignKeyConstraint(["organization_id", "payment_id"],
                                           ["payments.organization_id", "payments.id"],
                                           name="fk_financial_documents_org_payment"),
                      ForeignKeyConstraint(["organization_id", "dispute_id"],
                                           ["disputes.organization_id", "disputes.id"],
                                           name="fk_financial_documents_org_dispute"),
                      CheckConstraint("source IN ('staff','customer')",
                                      name="ck_financial_documents_source"),
                      CheckConstraint("document_type IN ("
                                      + ",".join(f"'{t}'" for t in DOCUMENT_TYPES) + ")",
                                      name="ck_financial_documents_type"),
                      Index("ix_financial_documents_org_invoice", "organization_id",
                            "invoice_id"),
                      Index("ix_financial_documents_org_payment", "organization_id",
                            "payment_id"),
                      Index("ix_financial_documents_org_dispute", "organization_id",
                            "dispute_id"),)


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
    # Phase 5 external, cash and cheque payments. Only status 'confirmed' affects balances.
    received_on: Mapped[datetime | None] = mapped_column(Date)
    received_by: Mapped[UUID | None] = mapped_column(Uuid, ForeignKey(
        "users.id", name="fk_payments_received_by"))
    recorded_by: Mapped[UUID | None] = mapped_column(Uuid, ForeignKey(
        "users.id", name="fk_payments_recorded_by"))
    approved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Invoices the payer intended; applied through the locked allocation service on approval.
    allocation_plan: Mapped[list | None] = mapped_column(JSON)
    instrument_number: Mapped[str | None] = mapped_column(String(40))
    instrument_bank: Mapped[str | None] = mapped_column(String(100))
    instrument_date: Mapped[datetime | None] = mapped_column(Date)
    cleared_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancel_reason: Mapped[str | None] = mapped_column(String(500))
    # Bank credit that proves receipt (bank/UPI/cheque) or the gateway settlement it arrived in.
    bank_transaction_id: Mapped[UUID | None] = mapped_column(Uuid)
    settlement_transaction_id: Mapped[UUID | None] = mapped_column(Uuid)
    __table_args__ = (ForeignKeyConstraint(["organization_id", "customer_id"],
                                           ["customers.organization_id", "customers.id"]),
                      ForeignKeyConstraint(["organization_id", "bank_transaction_id"],
                                           ["bank_transactions.organization_id",
                                            "bank_transactions.id"],
                                           name="fk_payments_org_bank_transaction",
                                           use_alter=True),
                      ForeignKeyConstraint(["organization_id", "settlement_transaction_id"],
                                           ["bank_transactions.organization_id",
                                            "bank_transactions.id"],
                                           name="fk_payments_org_settlement_transaction",
                                           use_alter=True),
                      # One bank credit can prove at most one payment (no double counting).
                      Index("uq_payments_bank_transaction", "bank_transaction_id", unique=True,
                            postgresql_where=text("bank_transaction_id IS NOT NULL")),
                      ForeignKeyConstraint(["organization_id", "payment_link_id"],
                                           ["razorpay_payment_links.organization_id",
                                            "razorpay_payment_links.id"],
                                           name="fk_payments_org_payment_link"),
                      UniqueConstraint("organization_id", "id"),
                      UniqueConstraint("provider", "provider_payment_id"),
                      # Phase 5: a reference is unique among live payments; a cancelled
                      # (reversed, bounced, rejected) payment keeps its history and frees it.
                      Index("uq_payments_live_reference", "organization_id", "method",
                            "external_reference", unique=True,
                            postgresql_where=text("status IN ('pending','confirmed','refunded')")),
                      CheckConstraint("amount_paise > 0"),
                      CheckConstraint("refunded_paise >= 0 AND refunded_paise <= amount_paise",
                                      name="ck_payments_refunded_range"),
                      CheckConstraint("settlement_status IN ('not_applicable','unsettled','settled')",
                                      name="ck_payments_settlement_status"),
                      CheckConstraint("status IN ('pending','confirmed','failed','refunded',"
                                      "'cancelled')", name="payments_status_check"),
                      CheckConstraint("method IN ('razorpay','bank','upi','cash','cheque')",
                                      name="payments_method_check"),)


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
    # Set when the adjustment is the conditional outcome of a negotiated agreement.
    agreement_id: Mapped[UUID | None] = mapped_column(Uuid, unique=True)
    __table_args__ = (ForeignKeyConstraint(["organization_id", "invoice_id"],
                                           ["invoices.organization_id", "invoices.id"]),
                      ForeignKeyConstraint(["organization_id", "agreement_id"],
                                           ["payment_agreements.organization_id",
                                            "payment_agreements.id"],
                                           name="fk_financial_adjustments_org_agreement"),
                      CheckConstraint("status IN ('proposed','approved','rejected','reversed')"),
                      CheckConstraint("amount_paise <> 0"),)


ACTIVE_LINK_STATUSES = ("created", "partially_paid")


class RazorpayPaymentLink(TenantRecord):
    __tablename__ = "razorpay_payment_links"
    invoice_id: Mapped[UUID] = mapped_column(Uuid)
    provider_link_id: Mapped[str] = mapped_column(String(150), unique=True)
    url: Mapped[str] = mapped_column(String(1000))
    status: Mapped[str] = mapped_column(String(30))
    # Phase 4: links collect either the invoice balance or one instalment.
    purpose: Mapped[str] = mapped_column(String(20), default="invoice", server_default="invoice")
    instalment_id: Mapped[UUID | None] = mapped_column(Uuid)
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
                      ForeignKeyConstraint(["organization_id", "instalment_id"],
                                           ["instalment_schedules.organization_id",
                                            "instalment_schedules.id"],
                                           name="fk_payment_links_org_instalment"),
                      CheckConstraint("purpose IN ('invoice','instalment')",
                                      name="ck_payment_links_purpose"),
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


DISPUTE_CATEGORIES = ("general", "incorrect_amount", "incomplete_delivery", "quality_issue",
                      "missing_documents", "approval_delay", "expected_payment_date")
DISPUTE_STATUSES = ("open", "reviewing", "awaiting_customer", "resolved", "rejected")
PRIORITIES = ("low", "medium", "high", "urgent")


def _in(values: tuple[str, ...]) -> str:
    return ",".join(f"'{value}'" for value in values)


class Dispute(TenantRecord):
    """A customer resolution request. Never changes invoice balances by itself."""
    __tablename__ = "disputes"
    invoice_id: Mapped[UUID] = mapped_column(Uuid)
    customer_id: Mapped[UUID] = mapped_column(Uuid)
    status: Mapped[str] = mapped_column(String(20), default="open")
    reason: Mapped[str] = mapped_column(Text)
    category: Mapped[str] = mapped_column(String(30), default="general", server_default="general")
    priority: Mapped[str] = mapped_column(String(10), default="medium", server_default="medium")
    raised_by_type: Mapped[str] = mapped_column(String(20), default="customer",
                                                server_default="customer")
    disputed_amount_paise: Mapped[int | None] = mapped_column(BigInteger)
    expected_payment_date: Mapped[datetime | None] = mapped_column(Date)
    assigned_to: Mapped[UUID | None] = mapped_column(Uuid, ForeignKey("users.id"))
    assigned_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolution_reason: Mapped[str | None] = mapped_column(Text)
    resolved_by: Mapped[UUID | None] = mapped_column(Uuid, ForeignKey("users.id"))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_activity_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (UniqueConstraint("organization_id", "id"),
                      ForeignKeyConstraint(["organization_id", "invoice_id"],
                                           ["invoices.organization_id", "invoices.id"]),
                      ForeignKeyConstraint(["organization_id", "customer_id"],
                                           ["customers.organization_id", "customers.id"]),
                      CheckConstraint(f"status IN ({_in(DISPUTE_STATUSES)})",
                                      name="disputes_status_check"),
                      CheckConstraint(f"category IN ({_in(DISPUTE_CATEGORIES)})",
                                      name="ck_disputes_category"),
                      CheckConstraint(f"priority IN ({_in(PRIORITIES)})",
                                      name="ck_disputes_priority"),
                      CheckConstraint("raised_by_type IN ('customer','staff')",
                                      name="ck_disputes_raised_by_type"),
                      CheckConstraint("disputed_amount_paise IS NULL OR disputed_amount_paise > 0",
                                      name="ck_disputes_disputed_amount"),
                      Index("ix_disputes_org_status", "organization_id", "status"),)


class DisputeMessage(TenantRecord):
    __tablename__ = "dispute_messages"
    dispute_id: Mapped[UUID] = mapped_column(Uuid)
    sender_type: Mapped[str] = mapped_column(String(20))
    body: Mapped[str] = mapped_column(Text)
    author_user_id: Mapped[UUID | None] = mapped_column(Uuid, ForeignKey("users.id"))
    document_id: Mapped[UUID | None] = mapped_column(Uuid)
    __table_args__ = (ForeignKeyConstraint(["organization_id", "dispute_id"],
                                           ["disputes.organization_id", "disputes.id"]),
                      ForeignKeyConstraint(["organization_id", "document_id"],
                                           ["financial_documents.organization_id",
                                            "financial_documents.id"],
                                           name="fk_dispute_messages_org_document"),
                      CheckConstraint("sender_type IN ('customer','staff','system')",
                                      name="ck_dispute_messages_sender_type"),
                      Index("ix_dispute_messages_dispute", "dispute_id", "created_at"),)


class DocumentRequest(TenantRecord):
    """to_customer: staff asks the customer; to_business: customer asks for PO/delivery docs."""
    __tablename__ = "document_requests"
    dispute_id: Mapped[UUID] = mapped_column(Uuid)
    description: Mapped[str] = mapped_column(String(500))
    status: Mapped[str] = mapped_column(String(20), default="open")
    document_id: Mapped[UUID | None] = mapped_column(Uuid)
    direction: Mapped[str] = mapped_column(String(20), default="to_customer",
                                           server_default="to_customer")
    requested_by: Mapped[UUID | None] = mapped_column(Uuid, ForeignKey("users.id"))
    due_date: Mapped[datetime | None] = mapped_column(Date)
    fulfilled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    reviewed_by: Mapped[UUID | None] = mapped_column(Uuid, ForeignKey("users.id"))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    review_note: Mapped[str | None] = mapped_column(String(500))
    __table_args__ = (ForeignKeyConstraint(["organization_id", "dispute_id"],
                                           ["disputes.organization_id", "disputes.id"]),
                      ForeignKeyConstraint(["organization_id", "document_id"],
                                           ["financial_documents.organization_id",
                                            "financial_documents.id"]),
                      CheckConstraint("status IN ('open','submitted','accepted','rejected')"),
                      CheckConstraint("direction IN ('to_customer','to_business')",
                                      name="ck_document_requests_direction"),)


AGREEMENT_KINDS = ("extension", "instalment", "commitment", "early_discount")
AGREEMENT_STATUSES = ("proposed", "accepted", "rejected", "cancelled", "countered", "expired",
                      "replaced", "completed")
DECISIONS = ("pending", "accepted", "rejected")
INSTALMENT_STATUSES = ("pending", "partially_paid", "paid", "missed", "cancelled")


class PaymentAgreement(TenantRecord):
    """One negotiation proposal. Counteroffers create a new row; earlier rows are preserved."""
    __tablename__ = "payment_agreements"
    invoice_id: Mapped[UUID] = mapped_column(Uuid)
    status: Mapped[str] = mapped_column(String(20), default="proposed")
    proposed_due_date: Mapped[datetime | None] = mapped_column(Date)
    approved_by: Mapped[UUID | None] = mapped_column(Uuid, ForeignKey("users.id"))
    kind: Mapped[str] = mapped_column(String(20), default="extension", server_default="extension")
    proposed_by_type: Mapped[str] = mapped_column(String(20), default="customer",
                                                  server_default="customer")
    proposed_by_user_id: Mapped[UUID | None] = mapped_column(Uuid, ForeignKey("users.id"))
    previous_agreement_id: Mapped[UUID | None] = mapped_column(Uuid)
    replaces_agreement_id: Mapped[UUID | None] = mapped_column(Uuid)
    payable_paise: Mapped[int | None] = mapped_column(BigInteger)
    amount_paise: Mapped[int | None] = mapped_column(BigInteger)
    discount_paise: Mapped[int | None] = mapped_column(BigInteger)
    discount_deadline: Mapped[datetime | None] = mapped_column(Date)
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    proposed_schedule: Mapped[list | None] = mapped_column(JSON)
    eligibility: Mapped[dict | None] = mapped_column(JSON)
    note: Mapped[str | None] = mapped_column(Text)
    customer_decision: Mapped[str] = mapped_column(String(20), default="pending",
                                                   server_default="pending")
    business_decision: Mapped[str] = mapped_column(String(20), default="pending",
                                                   server_default="pending")
    customer_decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    business_decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decision_reason: Mapped[str | None] = mapped_column(Text)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelled_by: Mapped[UUID | None] = mapped_column(Uuid, ForeignKey("users.id"))
    cancel_reason: Mapped[str | None] = mapped_column(Text)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (UniqueConstraint("organization_id", "id"),
                      ForeignKeyConstraint(["organization_id", "invoice_id"],
                                           ["invoices.organization_id", "invoices.id"]),
                      ForeignKeyConstraint(["organization_id", "previous_agreement_id"],
                                           ["payment_agreements.organization_id",
                                            "payment_agreements.id"],
                                           name="fk_payment_agreements_org_previous"),
                      ForeignKeyConstraint(["organization_id", "replaces_agreement_id"],
                                           ["payment_agreements.organization_id",
                                            "payment_agreements.id"],
                                           name="fk_payment_agreements_org_replaces"),
                      CheckConstraint(f"status IN ({_in(AGREEMENT_STATUSES)})",
                                      name="payment_agreements_status_check"),
                      CheckConstraint(f"kind IN ({_in(AGREEMENT_KINDS)})",
                                      name="ck_payment_agreements_kind"),
                      CheckConstraint("proposed_by_type IN ('customer','business')",
                                      name="ck_payment_agreements_proposed_by_type"),
                      CheckConstraint(f"customer_decision IN ({_in(DECISIONS)})",
                                      name="ck_payment_agreements_customer_decision"),
                      CheckConstraint(f"business_decision IN ({_in(DECISIONS)})",
                                      name="ck_payment_agreements_business_decision"),
                      CheckConstraint("(payable_paise IS NULL OR payable_paise > 0) AND "
                                      "(amount_paise IS NULL OR amount_paise > 0) AND "
                                      "(discount_paise IS NULL OR discount_paise > 0)",
                                      name="ck_payment_agreements_amounts"),
                      # One open proposal and one active agreement per invoice.
                      Index("uq_payment_agreements_open_invoice", "organization_id", "invoice_id",
                            unique=True, postgresql_where=text("status = 'proposed'")),
                      Index("uq_payment_agreements_active_invoice", "organization_id",
                            "invoice_id", unique=True,
                            postgresql_where=text("status = 'accepted'")),)


class InstalmentSchedule(TenantRecord):
    __tablename__ = "instalment_schedules"
    agreement_id: Mapped[UUID] = mapped_column(Uuid)
    due_date: Mapped[datetime] = mapped_column(Date)
    amount_paise: Mapped[int] = mapped_column(BigInteger)
    invoice_id: Mapped[UUID] = mapped_column(Uuid)
    sequence: Mapped[int] = mapped_column(Integer)
    paid_paise: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    status: Mapped[str] = mapped_column(String(20), default="pending", server_default="pending")
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    missed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (UniqueConstraint("organization_id", "id"),
                      ForeignKeyConstraint(["organization_id", "agreement_id"],
                                           ["payment_agreements.organization_id", "payment_agreements.id"]),
                      ForeignKeyConstraint(["organization_id", "invoice_id"],
                                           ["invoices.organization_id", "invoices.id"],
                                           name="fk_instalment_schedules_org_invoice"),
                      UniqueConstraint("agreement_id", "sequence",
                                       name="uq_instalment_schedules_agreement_sequence"),
                      CheckConstraint("amount_paise > 0"),
                      CheckConstraint("paid_paise >= 0 AND paid_paise <= amount_paise",
                                      name="ck_instalment_schedules_paid"),
                      CheckConstraint(f"status IN ({_in(INSTALMENT_STATUSES)})",
                                      name="ck_instalment_schedules_status"),
                      Index("ix_instalment_schedules_status_due", "organization_id", "status",
                            "due_date"),)


class BankStatementImport(TenantRecord):
    __tablename__ = "bank_statement_imports"
    filename: Mapped[str] = mapped_column(String(255))
    sha256: Mapped[str] = mapped_column(String(64))
    imported_by: Mapped[UUID] = mapped_column(Uuid, ForeignKey("users.id"))
    # Phase 5 statement import details.
    status: Mapped[str] = mapped_column(String(20), default="completed",
                                        server_default="completed")
    account_identifier: Mapped[str] = mapped_column(String(64), default="", server_default="")
    column_mapping: Mapped[dict | None] = mapped_column(JSON)
    row_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    imported_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    duplicate_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    rejected_count: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    errors: Mapped[list | None] = mapped_column(JSON)
    statement_from: Mapped[datetime | None] = mapped_column(Date)
    statement_to: Mapped[datetime | None] = mapped_column(Date)
    opening_balance_paise: Mapped[int | None] = mapped_column(BigInteger)
    closing_balance_paise: Mapped[int | None] = mapped_column(BigInteger)
    size_bytes: Mapped[int | None] = mapped_column(BigInteger)
    __table_args__ = (UniqueConstraint("organization_id", "id"),
                      UniqueConstraint("organization_id", "sha256"),
                      CheckConstraint("status IN ('processing','completed','failed')",
                                      name="ck_bank_statement_imports_status"),)


class BankTransaction(TenantRecord):
    __tablename__ = "bank_transactions"
    import_id: Mapped[UUID] = mapped_column(Uuid)
    external_id: Mapped[str | None] = mapped_column(String(150))
    fingerprint: Mapped[str] = mapped_column(String(64))
    booked_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    amount_paise: Mapped[int] = mapped_column(BigInteger)
    reference: Mapped[str | None] = mapped_column(String(300))
    status: Mapped[str] = mapped_column(String(20), default="unmatched")
    # Phase 5. amount_paise is signed: credits positive, debits negative.
    description: Mapped[str] = mapped_column(String(500), default="", server_default="")
    account_identifier: Mapped[str] = mapped_column(String(64), default="", server_default="")
    direction: Mapped[str] = mapped_column(String(6), default="credit", server_default="credit")
    balance_paise: Mapped[int | None] = mapped_column(BigInteger)
    classification: Mapped[str] = mapped_column(String(30), default="customer_receipt",
                                                server_default="customer_receipt")
    row_number: Mapped[int | None] = mapped_column(Integer)
    reviewed_by: Mapped[UUID | None] = mapped_column(Uuid, ForeignKey(
        "users.id", name="fk_bank_transactions_reviewed_by"))
    review_note: Mapped[str | None] = mapped_column(String(500))
    __table_args__ = (UniqueConstraint("organization_id", "id"),
                      ForeignKeyConstraint(["organization_id", "import_id"],
                                           ["bank_statement_imports.organization_id",
                                            "bank_statement_imports.id"]),
                      UniqueConstraint("organization_id", "fingerprint"),
                      # A bank reference is unique per account and direction, not organization-wide:
                      # an internal transfer shows the same UTR as a debit and a credit.
                      UniqueConstraint("organization_id", "account_identifier", "external_id",
                                       "direction",
                                       name="uq_bank_transactions_account_reference"),
                      CheckConstraint("amount_paise <> 0"),
                      CheckConstraint("status IN ('unmatched','recommended','partially_matched',"
                                      "'confirmed','ignored')",
                                      name="bank_transactions_status_check"),
                      CheckConstraint("classification IN ('customer_receipt','gateway_settlement',"
                                      "'cash_deposit','debit','other')",
                                      name="ck_bank_transactions_classification"),
                      CheckConstraint("(direction = 'credit') = (amount_paise > 0)",
                                      name="ck_bank_transactions_direction"),
                      CheckConstraint("(classification = 'debit') = (direction = 'debit')",
                                      name="ck_bank_transactions_debit_class"),
                      Index("ix_bank_transactions_org_status", "organization_id", "status",
                            "classification"),)


class ReconciliationRecommendation(TenantRecord):
    __tablename__ = "reconciliation_recommendations"
    transaction_id: Mapped[UUID] = mapped_column(Uuid)
    candidate_invoice_ids: Mapped[list] = mapped_column(JSON)
    scores: Mapped[dict] = mapped_column(JSON)
    factors: Mapped[dict] = mapped_column(JSON)
    model_version: Mapped[str] = mapped_column(String(100))
    requires_review: Mapped[bool] = mapped_column(Boolean, default=True)
    # Phase 5: which engine produced it, why a fallback happened, the full ranked list.
    engine: Mapped[str] = mapped_column(String(20), default="rule_based",
                                        server_default="rule_based")
    fallback_reason: Mapped[str | None] = mapped_column(String(300))
    candidates: Mapped[list | None] = mapped_column(JSON)
    no_match: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    scores_calibrated: Mapped[bool] = mapped_column(Boolean, default=False,
                                                    server_default="false")
    status: Mapped[str] = mapped_column(String(20), default="active", server_default="active")
    requested_by: Mapped[UUID | None] = mapped_column(Uuid, ForeignKey(
        "users.id", name="fk_reconciliation_recommendations_requested_by"))
    __table_args__ = (UniqueConstraint("organization_id", "id"),
                      ForeignKeyConstraint(["organization_id", "transaction_id"],
                                           ["bank_transactions.organization_id",
                                            "bank_transactions.id"]),
                      CheckConstraint("engine IN ('rule_based','ml')",
                                      name="ck_reconciliation_recommendations_engine"),
                      CheckConstraint("status IN ('active','superseded','accepted','rejected')",
                                      name="ck_reconciliation_recommendations_status"),
                      Index("ix_reconciliation_recommendations_txn", "organization_id",
                            "transaction_id", "created_at"),)


class ReconciliationDecision(TenantRecord):
    __tablename__ = "reconciliation_decisions"
    transaction_id: Mapped[UUID] = mapped_column(Uuid)
    recommendation_id: Mapped[UUID | None] = mapped_column(Uuid)
    payment_id: Mapped[UUID | None] = mapped_column(Uuid)
    actor_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey("users.id"))
    action: Mapped[str] = mapped_column(String(20))
    reason: Mapped[str | None] = mapped_column(String(500))
    # Phase 5: labelled feedback for retraining. Never read back into financial balances.
    allocations: Mapped[list | None] = mapped_column(JSON)
    recommended_invoice_ids: Mapped[list | None] = mapped_column(JSON)
    model_version: Mapped[str | None] = mapped_column(String(100))
    engine: Mapped[str | None] = mapped_column(String(20))
    features: Mapped[dict | None] = mapped_column(JSON)
    __table_args__ = (ForeignKeyConstraint(["organization_id", "transaction_id"],
                                           ["bank_transactions.organization_id",
                                            "bank_transactions.id"]),
                      ForeignKeyConstraint(["organization_id", "recommendation_id"],
                                           ["reconciliation_recommendations.organization_id",
                                            "reconciliation_recommendations.id"]),
                      ForeignKeyConstraint(["organization_id", "payment_id"],
                                           ["payments.organization_id", "payments.id"]),
                      CheckConstraint("action IN ('confirmed','corrected','rejected',"
                                      "'no_match','reversed')",
                                      name="reconciliation_decisions_action_check"),
                      Index("ix_reconciliation_decisions_org_created", "organization_id",
                            "created_at"),)


OBLIGATION_CATEGORIES = ("salary", "rent", "supplier", "utility", "loan_repayment", "tax",
                         "other")
OBLIGATION_STATUSES = ("planned", "paid", "cancelled")
OBLIGATION_RECURRENCES = ("none", "weekly", "monthly")
# Prototype rule: these categories are never offered for rescheduling.
NON_DEFERRABLE_CATEGORIES = ("salary", "loan_repayment", "tax")


class FinancialObligation(TenantRecord):
    """An upcoming outflow. Linking a payable invoice makes this row its only cash-flow entry."""
    __tablename__ = "financial_obligations"
    supplier_id: Mapped[UUID | None] = mapped_column(Uuid)
    description: Mapped[str] = mapped_column(String(500))
    due_date: Mapped[datetime] = mapped_column(Date)
    amount_paise: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(20), default="planned")
    # Phase 6
    category: Mapped[str] = mapped_column(String(20), default="other", server_default="other")
    invoice_id: Mapped[UUID | None] = mapped_column(Uuid)
    reference: Mapped[str | None] = mapped_column(String(100))
    recurrence: Mapped[str] = mapped_column(String(10), default="none", server_default="none")
    recurrence_end_date: Mapped[datetime | None] = mapped_column(Date)
    is_deferrable: Mapped[bool] = mapped_column(Boolean, default=False, server_default="false")
    max_deferral_days: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    notes: Mapped[str | None] = mapped_column(String(1000))
    paid_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancelled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_by: Mapped[UUID | None] = mapped_column(Uuid, ForeignKey(
        "users.id", name="fk_financial_obligations_created_by"))
    __table_args__ = (ForeignKeyConstraint(["organization_id", "supplier_id"],
                                           ["suppliers.organization_id", "suppliers.id"]),
                      ForeignKeyConstraint(["organization_id", "invoice_id"],
                                           ["invoices.organization_id", "invoices.id"],
                                           name="fk_financial_obligations_org_invoice"),
                      UniqueConstraint("organization_id", "id",
                                       name="uq_financial_obligations_org_id"),
                      UniqueConstraint("organization_id", "reference",
                                       name="uq_financial_obligations_org_reference"),
                      CheckConstraint("amount_paise > 0"),
                      CheckConstraint("status IN ('planned','paid','cancelled')"),
                      CheckConstraint(f"category IN ({_in(OBLIGATION_CATEGORIES)})",
                                      name="ck_financial_obligations_category"),
                      CheckConstraint(f"recurrence IN ({_in(OBLIGATION_RECURRENCES)})",
                                      name="ck_financial_obligations_recurrence"),
                      CheckConstraint("max_deferral_days >= 0 AND max_deferral_days <= 180 AND "
                                      "(is_deferrable OR max_deferral_days = 0)",
                                      name="ck_financial_obligations_deferral"),
                      CheckConstraint(f"NOT (is_deferrable AND category IN "
                                      f"({_in(NON_DEFERRABLE_CATEGORIES)}))",
                                      name="ck_financial_obligations_non_deferrable"),
                      CheckConstraint("invoice_id IS NULL OR recurrence = 'none'",
                                      name="ck_financial_obligations_invoice_one_off"),
                      # A payable invoice can back at most one live obligation.
                      Index("uq_financial_obligations_invoice", "organization_id", "invoice_id",
                            unique=True, postgresql_where=text(
                                "invoice_id IS NOT NULL AND status <> 'cancelled'")),
                      Index("ix_financial_obligations_status_due", "organization_id", "status",
                            "due_date"),)


CASH_BALANCE_KINDS = ("bank", "physical_cash")
CASH_BALANCE_SOURCES = ("bank_statement", "manual_entry", "cash_count")


class CashBalanceSnapshot(TenantRecord):
    """A verified closing balance for one bank account or cash box at a point in time.

    Movements after `as_of` are added from bank transactions (bank) or the cash ledger
    (physical cash); payments are never added on top, so nothing is counted twice.
    """
    __tablename__ = "cash_balance_snapshots"
    kind: Mapped[str] = mapped_column(String(20))
    account_label: Mapped[str] = mapped_column(String(100))
    balance_paise: Mapped[int] = mapped_column(BigInteger)
    as_of: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    source: Mapped[str] = mapped_column(String(20))
    statement_import_id: Mapped[UUID | None] = mapped_column(Uuid)
    recorded_by: Mapped[UUID | None] = mapped_column(Uuid, ForeignKey(
        "users.id", name="fk_cash_balance_snapshots_recorded_by"))
    note: Mapped[str | None] = mapped_column(String(500))
    __table_args__ = (ForeignKeyConstraint(["organization_id", "statement_import_id"],
                                           ["bank_statement_imports.organization_id",
                                            "bank_statement_imports.id"],
                                           name="fk_cash_balance_snapshots_org_import"),
                      UniqueConstraint("organization_id", "kind", "account_label", "as_of",
                                       name="uq_cash_balance_snapshots_point"),
                      CheckConstraint(f"kind IN ({_in(CASH_BALANCE_KINDS)})",
                                      name="ck_cash_balance_snapshots_kind"),
                      CheckConstraint(f"source IN ({_in(CASH_BALANCE_SOURCES)})",
                                      name="ck_cash_balance_snapshots_source"),
                      CheckConstraint("(kind = 'bank' AND source IN ('bank_statement',"
                                      "'manual_entry')) OR (kind = 'physical_cash' AND "
                                      "source IN ('cash_count','manual_entry'))",
                                      name="ck_cash_balance_snapshots_kind_source"),
                      CheckConstraint("kind = 'bank' OR balance_paise >= 0",
                                      name="ck_cash_balance_snapshots_cash_nonnegative"),
                      Index("ix_cash_balance_snapshots_latest", "organization_id", "kind",
                            "account_label", "as_of"),)


class CashLedgerEntry(TenantRecord):
    __tablename__ = "cash_ledger"
    amount_paise: Mapped[int] = mapped_column(BigInteger)
    source_type: Mapped[str] = mapped_column(String(40))
    source_id: Mapped[UUID] = mapped_column(Uuid)
    description: Mapped[str] = mapped_column(String(500))
    # Phase 5: physical cash on hand only. Signed: receipts +, deposits to bank and reversals -.
    entry_date: Mapped[datetime | None] = mapped_column(Date)
    created_by: Mapped[UUID | None] = mapped_column(Uuid, ForeignKey(
        "users.id", name="fk_cash_ledger_created_by"))
    __table_args__ = (UniqueConstraint("organization_id", "source_type", "source_id"),
                      CheckConstraint("amount_paise <> 0"),
                      CheckConstraint("source_type IN ('cash_payment','cash_deposit',"
                                      "'cash_payment_reversal','cash_deposit_reversal')",
                                      name="ck_cash_ledger_source_type"),)


FINANCING_REQUEST_STATUSES = ("draft", "offers_generated", "offer_selected",
                              "simulated_submitted", "withdrawn", "closed")
# Statuses in which the invoice is committed to this simulated request.
ACTIVE_FINANCING_STATUSES = ("draft", "offers_generated", "offer_selected",
                             "simulated_submitted")
FINANCING_OFFER_STATUSES = ("generated", "selected", "declined", "superseded")


class FinancingRequest(TenantRecord):
    """A SIMULATED invoice financing request. CashBridge is not a lender; nothing is sent."""
    __tablename__ = "financing_requests"
    invoice_id: Mapped[UUID] = mapped_column(Uuid)
    requested_paise: Mapped[int] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(String(20), default="draft")
    # Phase 6
    invoice_outstanding_paise: Mapped[int] = mapped_column(BigInteger, default=0,
                                                           server_default="0")
    document_check: Mapped[dict | None] = mapped_column(JSON)
    eligibility: Mapped[dict | None] = mapped_column(JSON)
    selected_offer_id: Mapped[UUID | None] = mapped_column(Uuid)
    status_reason: Mapped[str | None] = mapped_column(String(500))
    created_by: Mapped[UUID | None] = mapped_column(Uuid, ForeignKey(
        "users.id", name="fk_financing_requests_created_by"))
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (UniqueConstraint("organization_id", "id"),
                      ForeignKeyConstraint(["organization_id", "invoice_id"],
                                           ["invoices.organization_id", "invoices.id"]),
                      CheckConstraint("requested_paise > 0"),
                      CheckConstraint(f"status IN ({_in(FINANCING_REQUEST_STATUSES)})",
                                      name="financing_requests_status_check"),
                      CheckConstraint("invoice_outstanding_paise >= 0",
                                      name="ck_financing_requests_outstanding"),
                      # One live (simulated) financing commitment per invoice.
                      Index("uq_financing_requests_active_invoice", "organization_id",
                            "invoice_id", unique=True, postgresql_where=text(
                                f"status IN ({_in(ACTIVE_FINANCING_STATUSES)})")),)


class FinancingOffer(TenantRecord):
    """An ILLUSTRATIVE offer computed from fixed prototype profiles; not a lender's offer."""
    __tablename__ = "simulated_financing_offers"
    request_id: Mapped[UUID] = mapped_column(Uuid)
    advance_paise: Mapped[int] = mapped_column(BigInteger)
    fee_paise: Mapped[int] = mapped_column(BigInteger)
    repayment_paise: Mapped[int] = mapped_column(BigInteger)
    # Phase 6
    profile_code: Mapped[str] = mapped_column(String(40), default="legacy",
                                              server_default="legacy")
    profile_label: Mapped[str] = mapped_column(String(100), default="Illustrative profile",
                                               server_default="Illustrative profile")
    advance_rate_bps: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    annual_rate_bps: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    processing_fee_bps: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    tenor_days: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    interest_paise: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    processing_fee_paise: Mapped[int] = mapped_column(BigInteger, default=0,
                                                      server_default="0")
    net_disbursal_paise: Mapped[int] = mapped_column(BigInteger, default=0, server_default="0")
    effective_annual_cost_bps: Mapped[int] = mapped_column(Integer, default=0,
                                                           server_default="0")
    status: Mapped[str] = mapped_column(String(20), default="generated",
                                        server_default="generated")
    assumptions: Mapped[dict | None] = mapped_column(JSON)
    __table_args__ = (UniqueConstraint("organization_id", "id",
                                       name="uq_simulated_financing_offers_org_id"),
                      ForeignKeyConstraint(["organization_id", "request_id"],
                                           ["financing_requests.organization_id",
                                            "financing_requests.id"]),
                      CheckConstraint("advance_paise > 0 AND fee_paise >= 0 AND repayment_paise > 0"),
                      CheckConstraint("interest_paise >= 0 AND processing_fee_paise >= 0 AND "
                                      "net_disbursal_paise >= 0 AND tenor_days >= 0",
                                      name="ck_simulated_financing_offers_costs"),
                      CheckConstraint(f"status IN ({_in(FINANCING_OFFER_STATUSES)})",
                                      name="ck_simulated_financing_offers_status"),)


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


NOTIFICATION_CATEGORIES = ("invoice_upcoming", "invoice_overdue", "instalment_upcoming",
                           "instalment_missed", "commitment_missed", "offer_expiring",
                           "dispute_update", "negotiation_update")


class Notification(TenantRecord):
    """In-app notification; dedupe_key makes scheduled reminders idempotent."""
    __tablename__ = "notifications"
    recipient_type: Mapped[str] = mapped_column(String(20))
    user_id: Mapped[UUID | None] = mapped_column(Uuid, ForeignKey("users.id"))
    customer_id: Mapped[UUID | None] = mapped_column(Uuid)
    category: Mapped[str] = mapped_column(String(30))
    title: Mapped[str] = mapped_column(String(200))
    body: Mapped[str] = mapped_column(Text)
    entity_type: Mapped[str | None] = mapped_column(String(50))
    entity_id: Mapped[UUID | None] = mapped_column(Uuid)
    dedupe_key: Mapped[str] = mapped_column(String(200))
    read_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    email_status: Mapped[str] = mapped_column(String(20), default="not_requested",
                                              server_default="not_requested")
    email_attempts: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    __table_args__ = (ForeignKeyConstraint(["organization_id", "customer_id"],
                                           ["customers.organization_id", "customers.id"],
                                           name="fk_notifications_org_customer"),
                      UniqueConstraint("organization_id", "dedupe_key",
                                       name="uq_notifications_org_dedupe"),
                      CheckConstraint("recipient_type IN ('user','customer','organization')",
                                      name="ck_notifications_recipient_type"),
                      CheckConstraint("(recipient_type = 'user' AND user_id IS NOT NULL) OR "
                                      "(recipient_type = 'customer' AND customer_id IS NOT NULL) "
                                      "OR recipient_type = 'organization'",
                                      name="ck_notifications_recipient"),
                      CheckConstraint(f"category IN ({_in(NOTIFICATION_CATEGORIES)})",
                                      name="ck_notifications_category"),
                      CheckConstraint("email_status IN ('not_requested','pending','sent',"
                                      "'skipped','failed')",
                                      name="ck_notifications_email_status"),
                      Index("ix_notifications_recipient", "organization_id", "recipient_type",
                            "user_id", "customer_id", "created_at"),)


class NotificationPreference(TenantRecord):
    """Per user or per customer channel choices by category; absence means defaults."""
    __tablename__ = "notification_preferences"
    user_id: Mapped[UUID | None] = mapped_column(Uuid, ForeignKey("users.id"))
    customer_id: Mapped[UUID | None] = mapped_column(Uuid)
    category: Mapped[str] = mapped_column(String(30))
    in_app: Mapped[bool] = mapped_column(Boolean, default=True, server_default=text("true"))
    email: Mapped[bool] = mapped_column(Boolean, default=False, server_default=text("false"))
    __table_args__ = (ForeignKeyConstraint(["organization_id", "customer_id"],
                                           ["customers.organization_id", "customers.id"],
                                           name="fk_notification_preferences_org_customer"),
                      CheckConstraint("(user_id IS NULL) <> (customer_id IS NULL)",
                                      name="ck_notification_preferences_owner"),
                      CheckConstraint(f"category IN ({_in(NOTIFICATION_CATEGORIES)})",
                                      name="ck_notification_preferences_category"),
                      Index("uq_notification_preferences_user", "organization_id", "user_id",
                            "category", unique=True,
                            postgresql_where=text("user_id IS NOT NULL")),
                      Index("uq_notification_preferences_customer", "organization_id",
                            "customer_id", "category", unique=True,
                            postgresql_where=text("customer_id IS NOT NULL")),)
