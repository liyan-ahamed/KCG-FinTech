"""Phase 5 tables: external payment reporting, cash deposits, durable document blobs,
document extraction, procurement (purchase orders, goods receipts) and three-way matching.

Amounts are integer INR paise. Nothing in this module changes an invoice balance by itself:
balances still come only from confirmed payments' active allocations and approved adjustments.
"""

from datetime import datetime
from uuid import UUID

from sqlalchemy import (
    JSON,
    BigInteger,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    String,
    UniqueConstraint,
    Uuid,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from app.models.business import Record, TenantRecord, _in

EXTERNAL_METHODS = ("google_pay", "phonepe", "paytm", "upi", "neft", "rtgs", "imps",
                    "bank_transfer", "cheque", "other")
SUBMISSION_STATUSES = ("pending", "verified", "rejected", "cancelled")
DOCUMENT_TYPES = ("invoice", "purchase_order", "delivery_receipt", "credit_note",
                  "payment_receipt", "bank_statement", "other")
EXTRACTION_STATUSES = ("pending", "extracted", "ocr_unavailable", "failed", "verified",
                       "rejected", "applied")


class ExternalPaymentSubmission(TenantRecord):
    """A customer's claim that it paid outside Razorpay. Evidence, never money by itself."""
    __tablename__ = "external_payment_submissions"
    customer_id: Mapped[UUID] = mapped_column(Uuid)
    invoice_id: Mapped[UUID | None] = mapped_column(Uuid)
    method: Mapped[str] = mapped_column(String(20))
    amount_paise: Mapped[int] = mapped_column(BigInteger)
    paid_on: Mapped[datetime] = mapped_column(Date)
    reference: Mapped[str] = mapped_column(String(100))
    # Upper-cased, separator-free reference; uniqueness is enforced on this form.
    reference_key: Mapped[str] = mapped_column(String(100))
    payer_name: Mapped[str | None] = mapped_column(String(200))
    note: Mapped[str | None] = mapped_column(String(1000))
    document_id: Mapped[UUID | None] = mapped_column(Uuid)
    status: Mapped[str] = mapped_column(String(20), default="pending", server_default="pending")
    submitted_by_type: Mapped[str] = mapped_column(String(20), default="customer",
                                                   server_default="customer")
    submitted_by_user_id: Mapped[UUID | None] = mapped_column(Uuid, ForeignKey(
        "users.id", name="fk_external_submissions_user"))
    bank_transaction_id: Mapped[UUID | None] = mapped_column(Uuid)
    payment_id: Mapped[UUID | None] = mapped_column(Uuid)
    reviewed_by: Mapped[UUID | None] = mapped_column(Uuid, ForeignKey(
        "users.id", name="fk_external_submissions_reviewer"))
    reviewed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    review_note: Mapped[str | None] = mapped_column(String(500))
    __table_args__ = (UniqueConstraint("organization_id", "id"),
                      ForeignKeyConstraint(["organization_id", "customer_id"],
                                           ["customers.organization_id", "customers.id"]),
                      ForeignKeyConstraint(["organization_id", "invoice_id"],
                                           ["invoices.organization_id", "invoices.id"]),
                      ForeignKeyConstraint(["organization_id", "document_id"],
                                           ["financial_documents.organization_id",
                                            "financial_documents.id"],
                                           name="fk_external_submissions_document"),
                      ForeignKeyConstraint(["organization_id", "bank_transaction_id"],
                                           ["bank_transactions.organization_id",
                                            "bank_transactions.id"],
                                           name="fk_external_submissions_bank_txn"),
                      ForeignKeyConstraint(["organization_id", "payment_id"],
                                           ["payments.organization_id", "payments.id"],
                                           name="fk_external_submissions_payment"),
                      CheckConstraint("amount_paise > 0", name="ck_external_submissions_amount"),
                      CheckConstraint(f"method IN ({_in(EXTERNAL_METHODS)})",
                                      name="ck_external_submissions_method"),
                      CheckConstraint(f"status IN ({_in(SUBMISSION_STATUSES)})",
                                      name="ck_external_submissions_status"),
                      CheckConstraint("submitted_by_type IN ('customer','staff')",
                                      name="ck_external_submissions_submitter"),
                      # A live (pending or verified) claim per reference; rejected ones may retry.
                      Index("uq_external_submissions_live_reference", "organization_id",
                            "reference_key", unique=True,
                            postgresql_where=text("status IN ('pending','verified')")),
                      Index("ix_external_submissions_org_status", "organization_id", "status"),)


class CashDeposit(TenantRecord):
    """Physical cash moved into a bank account: an internal transfer, never income."""
    __tablename__ = "cash_deposits"
    amount_paise: Mapped[int] = mapped_column(BigInteger)
    deposited_on: Mapped[datetime] = mapped_column(Date)
    deposited_by: Mapped[UUID] = mapped_column(Uuid, ForeignKey("users.id",
                                                                name="fk_cash_deposits_user"))
    reference: Mapped[str] = mapped_column(String(100))
    account_identifier: Mapped[str] = mapped_column(String(64), default="", server_default="")
    status: Mapped[str] = mapped_column(String(20), default="recorded", server_default="recorded")
    bank_transaction_id: Mapped[UUID | None] = mapped_column(Uuid)
    note: Mapped[str | None] = mapped_column(String(500))
    reversed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (UniqueConstraint("organization_id", "id"),
                      UniqueConstraint("organization_id", "reference",
                                       name="uq_cash_deposits_reference"),
                      ForeignKeyConstraint(["organization_id", "bank_transaction_id"],
                                           ["bank_transactions.organization_id",
                                            "bank_transactions.id"],
                                           name="fk_cash_deposits_bank_txn"),
                      Index("uq_cash_deposits_bank_txn", "bank_transaction_id", unique=True,
                            postgresql_where=text("bank_transaction_id IS NOT NULL")),
                      CheckConstraint("amount_paise > 0", name="ck_cash_deposits_amount"),
                      CheckConstraint("status IN ('recorded','matched','reversed')",
                                      name="ck_cash_deposits_status"),)


class DocumentBlob(Record):
    """Durable document bytes in PostgreSQL, shared by every API replica."""
    __tablename__ = "document_blobs"
    organization_id: Mapped[UUID] = mapped_column(Uuid, ForeignKey(
        "organizations.id", name="fk_document_blobs_organization"), index=True)
    storage_key: Mapped[str] = mapped_column(String(500), unique=True)
    content: Mapped[bytes] = mapped_column(LargeBinary)
    sha256: Mapped[str] = mapped_column(String(64))
    size_bytes: Mapped[int] = mapped_column(BigInteger)


class DocumentExtraction(TenantRecord):
    """OCR or model output kept apart from approved records until a person verifies it."""
    __tablename__ = "document_extractions"
    document_id: Mapped[UUID] = mapped_column(Uuid)
    document_type: Mapped[str] = mapped_column(String(30))
    status: Mapped[str] = mapped_column(String(20), default="pending", server_default="pending")
    extractor: Mapped[str | None] = mapped_column(String(100))
    extractor_version: Mapped[str | None] = mapped_column(String(100))
    extracted: Mapped[dict | None] = mapped_column(JSON)
    field_confidence: Mapped[dict | None] = mapped_column(JSON)
    error: Mapped[str | None] = mapped_column(String(500))
    verified_data: Mapped[dict | None] = mapped_column(JSON)
    verified_by: Mapped[UUID | None] = mapped_column(Uuid, ForeignKey(
        "users.id", name="fk_document_extractions_verifier"))
    verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    applied_entity_type: Mapped[str | None] = mapped_column(String(50))
    applied_entity_id: Mapped[UUID | None] = mapped_column(Uuid)
    created_by: Mapped[UUID | None] = mapped_column(Uuid, ForeignKey(
        "users.id", name="fk_document_extractions_creator"))
    __table_args__ = (UniqueConstraint("organization_id", "id"),
                      ForeignKeyConstraint(["organization_id", "document_id"],
                                           ["financial_documents.organization_id",
                                            "financial_documents.id"],
                                           name="fk_document_extractions_document"),
                      CheckConstraint(f"document_type IN ({_in(DOCUMENT_TYPES)})",
                                      name="ck_document_extractions_type"),
                      CheckConstraint(f"status IN ({_in(EXTRACTION_STATUSES)})",
                                      name="ck_document_extractions_status"),
                      Index("ix_document_extractions_org_status", "organization_id", "status"),)


class PurchaseOrder(TenantRecord):
    __tablename__ = "purchase_orders"
    supplier_id: Mapped[UUID] = mapped_column(Uuid)
    number: Mapped[str] = mapped_column(String(80))
    order_date: Mapped[datetime | None] = mapped_column(Date)
    status: Mapped[str] = mapped_column(String(20), default="open", server_default="open")
    notes: Mapped[str | None] = mapped_column(String(1000))
    created_by: Mapped[UUID | None] = mapped_column(Uuid, ForeignKey(
        "users.id", name="fk_purchase_orders_creator"))
    __table_args__ = (UniqueConstraint("organization_id", "id"),
                      UniqueConstraint("organization_id", "number",
                                       name="uq_purchase_orders_number"),
                      ForeignKeyConstraint(["organization_id", "supplier_id"],
                                           ["suppliers.organization_id", "suppliers.id"],
                                           name="fk_purchase_orders_supplier"),
                      CheckConstraint("status IN ('open','closed','cancelled')",
                                      name="ck_purchase_orders_status"),)


class PurchaseOrderLine(TenantRecord):
    __tablename__ = "purchase_order_lines"
    purchase_order_id: Mapped[UUID] = mapped_column(Uuid)
    product_code: Mapped[str] = mapped_column(String(80))
    description: Mapped[str] = mapped_column(String(500))
    quantity: Mapped[int] = mapped_column(Integer)
    unit_price_paise: Mapped[int] = mapped_column(BigInteger)
    tax_rate_bps: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    __table_args__ = (UniqueConstraint("organization_id", "id"),
                      UniqueConstraint("purchase_order_id", "product_code",
                                       name="uq_purchase_order_lines_product"),
                      ForeignKeyConstraint(["organization_id", "purchase_order_id"],
                                           ["purchase_orders.organization_id",
                                            "purchase_orders.id"],
                                           name="fk_purchase_order_lines_po"),
                      CheckConstraint("quantity > 0 AND unit_price_paise >= 0 AND "
                                      "tax_rate_bps >= 0 AND tax_rate_bps <= 10000",
                                      name="ck_purchase_order_lines_amounts"),)


class GoodsReceipt(TenantRecord):
    __tablename__ = "goods_receipts"
    purchase_order_id: Mapped[UUID] = mapped_column(Uuid)
    number: Mapped[str] = mapped_column(String(80))
    received_on: Mapped[datetime] = mapped_column(Date)
    received_by: Mapped[UUID | None] = mapped_column(Uuid, ForeignKey(
        "users.id", name="fk_goods_receipts_user"))
    document_id: Mapped[UUID | None] = mapped_column(Uuid)
    __table_args__ = (UniqueConstraint("organization_id", "id"),
                      UniqueConstraint("organization_id", "number",
                                       name="uq_goods_receipts_number"),
                      ForeignKeyConstraint(["organization_id", "purchase_order_id"],
                                           ["purchase_orders.organization_id",
                                            "purchase_orders.id"],
                                           name="fk_goods_receipts_po"),
                      ForeignKeyConstraint(["organization_id", "document_id"],
                                           ["financial_documents.organization_id",
                                            "financial_documents.id"],
                                           name="fk_goods_receipts_document"),)


class GoodsReceiptLine(TenantRecord):
    __tablename__ = "goods_receipt_lines"
    goods_receipt_id: Mapped[UUID] = mapped_column(Uuid)
    product_code: Mapped[str] = mapped_column(String(80))
    quantity_received: Mapped[int] = mapped_column(Integer)
    quantity_rejected: Mapped[int] = mapped_column(Integer, default=0, server_default="0")
    __table_args__ = (ForeignKeyConstraint(["organization_id", "goods_receipt_id"],
                                           ["goods_receipts.organization_id",
                                            "goods_receipts.id"],
                                           name="fk_goods_receipt_lines_receipt"),
                      UniqueConstraint("goods_receipt_id", "product_code",
                                       name="uq_goods_receipt_lines_product"),
                      CheckConstraint("quantity_received >= 0 AND quantity_rejected >= 0 AND "
                                      "quantity_received + quantity_rejected > 0",
                                      name="ck_goods_receipt_lines_quantities"),)


class ThreeWayMatch(TenantRecord):
    """Result of comparing a supplier invoice with its PO and goods receipts.

    payment_hold stays true while discrepancies are unresolved. This never pays anything.
    """
    __tablename__ = "three_way_matches"
    invoice_id: Mapped[UUID] = mapped_column(Uuid)
    purchase_order_id: Mapped[UUID] = mapped_column(Uuid)
    status: Mapped[str] = mapped_column(String(20))
    discrepancies: Mapped[list] = mapped_column(JSON)
    summary: Mapped[dict] = mapped_column(JSON)
    payment_hold: Mapped[bool] = mapped_column(default=True, server_default="true")
    checked_by: Mapped[UUID | None] = mapped_column(Uuid, ForeignKey(
        "users.id", name="fk_three_way_matches_checker"))
    resolved_by: Mapped[UUID | None] = mapped_column(Uuid, ForeignKey(
        "users.id", name="fk_three_way_matches_resolver"))
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolution_note: Mapped[str | None] = mapped_column(String(1000))
    superseded_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    __table_args__ = (UniqueConstraint("organization_id", "id"),
                      ForeignKeyConstraint(["organization_id", "invoice_id"],
                                           ["invoices.organization_id", "invoices.id"],
                                           name="fk_three_way_matches_invoice"),
                      ForeignKeyConstraint(["organization_id", "purchase_order_id"],
                                           ["purchase_orders.organization_id",
                                            "purchase_orders.id"],
                                           name="fk_three_way_matches_po"),
                      CheckConstraint("status IN ('matched','discrepancy','resolved')",
                                      name="ck_three_way_matches_status"),
                      Index("uq_three_way_matches_current", "organization_id", "invoice_id",
                            unique=True, postgresql_where=text("superseded_at IS NULL")),)
