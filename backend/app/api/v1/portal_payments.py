"""Customer portal payment APIs. Access is limited to the invoice bound to the portal token.

Browser redirects and client-side success messages are never treated as proof of payment:
every value returned here is derived from verified, server-recorded payments.
"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.api.dependencies import PortalContext, portal_access
from app.api.v1.common import balance_out, payment_errors
from app.db.session import get_db
from app.integrations.razorpay.client import get_razorpay_client
from app.models import (
    Payment,
    PaymentAllocation,
    PaymentReceipt,
    RazorpayPaymentLink,
)
from app.schemas.payments import (
    BalanceOut,
    PaymentLinkRequest,
    PaymentOptionsOut,
    PaymentStatusOut,
    PortalPaymentLinkOut,
    PortalPaymentOut,
    ReceiptOut,
)
from app.services.instalments import active_agreement
from app.services.payment_links import RAZORPAY_MIN_PAISE, active_link, create_or_reuse_link

router = APIRouter(prefix="/portal/invoices/{invoice_id}", tags=["portal payments"])
Db = Annotated[Session, Depends(get_db)]
Portal = Annotated[PortalContext, Depends(portal_access)]


@router.get("/balance", response_model=BalanceOut)
def portal_balance(ctx: Portal, db: Db) -> BalanceOut:
    return balance_out(db, ctx.organization_id, ctx.invoice_id)


@router.get("/payment-options", response_model=PaymentOptionsOut)
def payment_options(ctx: Portal, db: Db) -> PaymentOptionsOut:
    balance = balance_out(db, ctx.organization_id, ctx.invoice_id)
    reason = None
    if balance.status != "issued":
        reason = "Invoice is not open for payment"
    elif balance.outstanding_paise <= 0:
        reason = "Invoice is fully paid"
    elif balance.outstanding_paise < RAZORPAY_MIN_PAISE:
        reason = "Remaining balance is below the online payment minimum; contact the supplier"
    elif active_agreement(db, ctx.organization_id, ctx.invoice_id) is not None:
        reason = "A payment agreement is active; pay through its instalment links"
    link = active_link(db, ctx.organization_id, ctx.invoice_id)
    payable = reason is None
    return PaymentOptionsOut(
        invoice_id=ctx.invoice_id, outstanding_paise=balance.outstanding_paise, payable=payable,
        reason=reason, full_payment_paise=balance.outstanding_paise if payable else 0,
        partial_payments_allowed=payable and balance.outstanding_paise >= 2 * RAZORPAY_MIN_PAISE,
        minimum_partial_paise=RAZORPAY_MIN_PAISE if payable else None,
        active_link=PortalPaymentLinkOut.model_validate(link) if link and payable else None)


@router.post("/payment-link", response_model=PortalPaymentLinkOut)
def portal_payment_link(ctx: Portal, db: Db,
                        body: PaymentLinkRequest | None = None) -> RazorpayPaymentLink:
    """Generate or reuse the authorized link. Amount is the verified outstanding balance;
    partial payments are chosen on the Razorpay page and booked from verified events."""
    body = body or PaymentLinkRequest()
    with payment_errors():
        link, _ = create_or_reuse_link(db, ctx.organization_id, ctx.invoice_id,
                                       accept_partial=body.accept_partial, actor_id=None,
                                       client_factory=get_razorpay_client)
        db.commit()
    return link


@router.get("/payments", response_model=list[PortalPaymentOut])
def portal_payments(ctx: Portal, db: Db) -> list[PortalPaymentOut]:
    """Verified payments only: confirmed or refunded payments recorded by the backend."""
    rows = db.execute(
        select(Payment, func.coalesce(func.sum(PaymentAllocation.amount_paise)
                                      .filter(PaymentAllocation.status == "active"), 0),
               PaymentReceipt.id)
        .join(PaymentAllocation, (PaymentAllocation.payment_id == Payment.id)
              & (PaymentAllocation.invoice_id == ctx.invoice_id), isouter=True)
        .join(PaymentReceipt, PaymentReceipt.payment_id == Payment.id, isouter=True)
        .where(Payment.organization_id == ctx.organization_id,
               Payment.customer_id == ctx.customer_id,
               Payment.status.in_(("confirmed", "refunded")),
               Payment.id.in_(select(PaymentAllocation.payment_id)
                              .where(PaymentAllocation.invoice_id == ctx.invoice_id))
               | Payment.payment_link_id.in_(select(RazorpayPaymentLink.id)
                                             .where(RazorpayPaymentLink.invoice_id
                                                    == ctx.invoice_id)))
        .group_by(Payment.id, PaymentReceipt.id).order_by(Payment.created_at.desc())).all()
    return [PortalPaymentOut(id=p.id, amount_paise=p.amount_paise,
                             allocated_to_invoice_paise=allocated,
                             refunded_paise=p.refunded_paise, status=p.status, method=p.method,
                             method_detail=p.method_detail,
                             transaction_reference=p.provider_payment_id,
                             captured_at=p.captured_at, receipt_id=receipt_id)
            for p, allocated, receipt_id in rows]


@router.get("/payment-status", response_model=PaymentStatusOut)
def portal_payment_status(ctx: Portal, db: Db) -> PaymentStatusOut:
    """Poll after returning from Razorpay. Reports only server-verified state."""
    balance = balance_out(db, ctx.organization_id, ctx.invoice_id)
    last = db.scalar(select(func.max(Payment.captured_at))
                     .join(PaymentAllocation, PaymentAllocation.payment_id == Payment.id)
                     .where(PaymentAllocation.invoice_id == ctx.invoice_id,
                            Payment.organization_id == ctx.organization_id))
    return PaymentStatusOut(invoice_id=ctx.invoice_id, payment_status=balance.payment_status,
                            outstanding_paise=balance.outstanding_paise,
                            last_verified_payment_at=last)


@router.get("/receipts", response_model=list[ReceiptOut])
def portal_receipts(ctx: Portal, db: Db) -> list[PaymentReceipt]:
    payment_ids = select(PaymentAllocation.payment_id).where(
        PaymentAllocation.organization_id == ctx.organization_id,
        PaymentAllocation.invoice_id == ctx.invoice_id)
    return list(db.scalars(select(PaymentReceipt)
                           .join(Payment, Payment.id == PaymentReceipt.payment_id)
                           .where(PaymentReceipt.organization_id == ctx.organization_id,
                                  Payment.customer_id == ctx.customer_id,
                                  PaymentReceipt.payment_id.in_(payment_ids))
                           .order_by(PaymentReceipt.created_at.desc())))


@router.get("/receipts/{receipt_id}", response_model=ReceiptOut)
def portal_receipt(receipt_id: UUID, ctx: Portal, db: Db) -> PaymentReceipt:
    receipt = next((r for r in portal_receipts(ctx, db) if r.id == receipt_id), None)
    if receipt is None:
        raise HTTPException(status_code=404, detail="Receipt not found")
    return receipt
