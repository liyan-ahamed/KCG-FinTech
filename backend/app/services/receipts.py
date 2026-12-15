"""Idempotent receipts: exactly one immutable receipt snapshot per confirmed payment."""

from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.models import Invoice, Payment, PaymentAllocation, PaymentReceipt
from app.services.balances import unapplied_paise


class ReceiptError(Exception):
    pass


def receipt_number(payment: Payment) -> str:
    return f"RCPT-{payment.id.hex[:12].upper()}"


def build_snapshot(session: Session, payment: Payment) -> dict:
    rows = session.execute(select(PaymentAllocation, Invoice.number)
                           .join(Invoice, (Invoice.id == PaymentAllocation.invoice_id)
                                 & (Invoice.organization_id == PaymentAllocation.organization_id))
                           .where(PaymentAllocation.organization_id == payment.organization_id,
                                  PaymentAllocation.payment_id == payment.id)
                           .order_by(PaymentAllocation.created_at)).all()
    return {
        "receipt_number": receipt_number(payment),
        "issued_at": datetime.now(UTC).isoformat(),
        "payment_id": str(payment.id),
        "amount_paise": payment.amount_paise,
        "currency": "INR",
        "method": payment.method,
        "method_detail": payment.method_detail,
        "provider": payment.provider,
        "transaction_reference": payment.provider_payment_id or payment.external_reference,
        "captured_at": payment.captured_at.isoformat() if payment.captured_at else None,
        "processing_status": payment.status,
        "verification_source": payment.verification_source,
        "settlement_status": payment.settlement_status,
        "allocations": [{"invoice_id": str(a.invoice_id), "invoice_number": number,
                         "amount_paise": a.amount_paise, "status": a.status}
                        for a, number in rows],
        "unapplied_paise": unapplied_paise(session, payment),
        "note": ("Payment captured by Razorpay. Funds are settled to the bank separately and are "
                 "not treated as bank cash until settlement is reconciled."
                 if payment.provider == "razorpay" else None),
    }


def ensure_receipt(session: Session, payment: Payment) -> PaymentReceipt:
    """Create the receipt once; repeated calls (and concurrent workers) return the same row."""
    if payment.status not in ("confirmed", "refunded"):
        raise ReceiptError("Receipts are only issued for confirmed payments")
    existing = get_receipt(session, payment.organization_id, payment.id)
    if existing is not None:
        return existing
    session.execute(insert(PaymentReceipt).values(
        organization_id=payment.organization_id, payment_id=payment.id,
        receipt_number=receipt_number(payment), snapshot=build_snapshot(session, payment))
        .on_conflict_do_nothing(index_elements=["payment_id"]))
    return get_receipt(session, payment.organization_id, payment.id)


def get_receipt(session: Session, organization_id: UUID, payment_id: UUID) -> PaymentReceipt | None:
    return session.scalar(select(PaymentReceipt)
                          .where(PaymentReceipt.organization_id == organization_id,
                                 PaymentReceipt.payment_id == payment_id))
