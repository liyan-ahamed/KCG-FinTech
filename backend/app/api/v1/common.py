"""Shared helpers for payment routes: error mapping and response builders."""

import logging
from contextlib import contextmanager
from uuid import UUID

from fastapi import HTTPException
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.integrations.razorpay.client import (
    RazorpayNotConfigured,
    RazorpayRequestError,
    RazorpayUnavailable,
)
from app.models import Invoice, Payment, PaymentAllocation
from app.schemas.payments import AllocationOut, BalanceOut, PaymentOut
from app.services.balances import invoice_balance, unapplied_paise
from app.services.payment_links import PaymentLinkError

logger = logging.getLogger(__name__)


@contextmanager
def payment_errors():
    try:
        yield
    except PaymentLinkError as exc:
        raise HTTPException(status_code=exc.status_code, detail=str(exc))
    except RazorpayNotConfigured:
        raise HTTPException(status_code=503, detail="Razorpay Test Mode is not configured")
    except RazorpayUnavailable:
        raise HTTPException(status_code=502, detail="Razorpay is temporarily unavailable")
    except RazorpayRequestError as exc:
        logger.warning("Razorpay rejected request", extra={"error_category": "razorpay_4xx"})
        raise HTTPException(status_code=502, detail=f"Razorpay rejected the request: "
                                                    f"{exc.description[:200]}")


def balance_out(db: Session, organization_id: UUID, invoice_id: UUID) -> BalanceOut:
    try:
        balance = invoice_balance(db, organization_id, invoice_id)
    except LookupError:
        raise HTTPException(status_code=404, detail="Invoice not found")
    number = db.scalar(select(Invoice.number).where(Invoice.id == invoice_id))
    return BalanceOut(invoice_id=balance.invoice_id, invoice_number=number, status=balance.status,
                      total_paise=balance.total_paise,
                      approved_adjustments_paise=balance.approved_adjustments_paise,
                      allocated_paise=balance.allocated_paise,
                      outstanding_paise=balance.outstanding_paise,
                      payment_status=balance.payment_status)


def payment_out(db: Session, payment: Payment) -> PaymentOut:
    allocations = db.scalars(select(PaymentAllocation)
                             .where(PaymentAllocation.organization_id == payment.organization_id,
                                    PaymentAllocation.payment_id == payment.id)
                             .order_by(PaymentAllocation.created_at)).all()
    return PaymentOut(id=payment.id, customer_id=payment.customer_id,
                      amount_paise=payment.amount_paise, refunded_paise=payment.refunded_paise,
                      unapplied_paise=unapplied_paise(db, payment), status=payment.status,
                      method=payment.method, method_detail=payment.method_detail,
                      provider=payment.provider, provider_payment_id=payment.provider_payment_id,
                      payment_link_id=payment.payment_link_id, captured_at=payment.captured_at,
                      verification_source=payment.verification_source,
                      settlement_status=payment.settlement_status,
                      # Captured gateway funds are not bank cash until settlement is reconciled.
                      # Physical cash is not bank cash until a recorded deposit moves it.
                      counts_as_bank_cash=(payment.settlement_status == "settled"
                                           or payment.method in ("bank", "upi", "cheque"))
                      and payment.status == "confirmed",
                      counts_as_physical_cash=payment.method == "cash"
                      and payment.status == "confirmed",
                      requires_review=payment.requires_review, review_reason=payment.review_reason,
                      allocations=[AllocationOut.model_validate(a) for a in allocations],
                      created_at=payment.created_at)
