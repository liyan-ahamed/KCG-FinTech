"""Cash payments, cheques and cash deposits (staff only).

Recording: any staff member. Approval / clearance / deposit matching: finance roles, and a
cash approver must differ from the recorder and the receiving employee. Reversals: owner/admin.
"""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.dependencies import OrgContext, org_member
from app.api.v1.resolution_common import Limit, paginate
from app.core import roles
from app.db.session import get_db
from app.models import CashDeposit, CashLedgerEntry, Payment
from app.schemas.reconciliation import (
    ApproveWithAllocations,
    CashCreate,
    CashLedgerOut,
    ChequeClear,
    ChequeCreate,
    DepositCreate,
    DepositMatch,
    DepositOut,
    OfflinePaymentOut,
    Reason,
)
from app.services import cash_payments as svc
from app.services.receipts import get_receipt

router = APIRouter(prefix="/organizations/{org_id}", tags=["cash and cheques"])
Db = Annotated[Session, Depends(get_db)]
Member = Annotated[OrgContext, Depends(org_member(*roles.READ))]
Writer = Annotated[OrgContext, Depends(org_member(*roles.WRITE))]
Finance = Annotated[OrgContext, Depends(org_member(*roles.FINANCE))]
Manager = Annotated[OrgContext, Depends(org_member(*roles.MANAGE))]


def _list(db: Session, ctx: OrgContext, method: str, status: str | None, cursor, limit):
    stmt = select(Payment).where(Payment.organization_id == ctx.organization_id,
                                 Payment.method == method)
    if status:
        stmt = stmt.where(Payment.status == status)
    rows, next_cursor = paginate(db, stmt, Payment, cursor, limit)
    return {"items": [OfflinePaymentOut.model_validate(r).model_dump(mode="json") for r in rows],
            "next_cursor": next_cursor}


# -- cash -----------------------------------------------------------------------------------

@router.post("/cash-payments", response_model=OfflinePaymentOut, status_code=201)
def record_cash(body: CashCreate, ctx: Writer, db: Db):
    payment = svc.record_cash(db, ctx.organization_id, customer_id=body.customer_id,
                              amount_paise=body.amount_paise, received_on=body.received_on,
                              received_by=body.received_by, voucher_number=body.voucher_number,
                              allocations=body.allocations, recorded_by=ctx.user_id,
                              note=body.note)
    db.commit()
    return payment


@router.get("/cash-payments", response_model=dict)
def list_cash(ctx: Member, db: Db, status: str | None = None, cursor: str | None = None,
              limit: int = Limit):
    return _list(db, ctx, "cash", status, cursor, limit)


@router.post("/cash-payments/{payment_id}/approve", response_model=dict)
def approve_cash(payment_id: UUID, ctx: Finance, db: Db,
                 body: ApproveWithAllocations | None = None):
    payment = svc.approve_cash(db, ctx.organization_id, payment_id, approver_id=ctx.user_id,
                               approver_role=ctx.role,
                               allocations=body.allocations if body else None)
    db.commit()
    receipt = get_receipt(db, ctx.organization_id, payment.id)
    return {"payment": OfflinePaymentOut.model_validate(payment).model_dump(mode="json"),
            "receipt": {"id": str(receipt.id), "receipt_number": receipt.receipt_number,
                        "snapshot": receipt.snapshot}}


@router.post("/cash-payments/{payment_id}/reject", response_model=OfflinePaymentOut)
def reject_cash(payment_id: UUID, body: Reason, ctx: Finance, db: Db):
    payment = svc.reject_pending(db, ctx.organization_id, payment_id, "cash", ctx.user_id,
                                 body.reason)
    db.commit()
    return payment


@router.post("/cash-payments/{payment_id}/reverse", response_model=OfflinePaymentOut)
def reverse_cash(payment_id: UUID, body: Reason, ctx: Manager, db: Db):
    payment = svc.reverse_cash(db, ctx.organization_id, payment_id, ctx.user_id, body.reason)
    db.commit()
    return payment


# -- cheques --------------------------------------------------------------------------------

@router.post("/cheque-payments", response_model=OfflinePaymentOut, status_code=201)
def record_cheque(body: ChequeCreate, ctx: Writer, db: Db):
    payment = svc.record_cheque(db, ctx.organization_id, customer_id=body.customer_id,
                                amount_paise=body.amount_paise,
                                cheque_number=body.cheque_number, bank_name=body.bank_name,
                                cheque_date=body.cheque_date, received_on=body.received_on,
                                received_by=body.received_by, allocations=body.allocations,
                                recorded_by=ctx.user_id)
    db.commit()
    return payment


@router.get("/cheque-payments", response_model=dict)
def list_cheques(ctx: Member, db: Db, status: str | None = None, cursor: str | None = None,
                 limit: int = Limit):
    return _list(db, ctx, "cheque", status, cursor, limit)


@router.post("/cheque-payments/{payment_id}/clear", response_model=OfflinePaymentOut)
def clear_cheque(payment_id: UUID, body: ChequeClear, ctx: Finance, db: Db):
    payment = svc.clear_cheque(db, ctx.organization_id, payment_id,
                               bank_transaction_id=body.bank_transaction_id,
                               actor_id=ctx.user_id, allocations=body.allocations)
    db.commit()
    return payment


@router.post("/cheque-payments/{payment_id}/bounce", response_model=OfflinePaymentOut)
def bounce_cheque(payment_id: UUID, body: Reason, ctx: Finance, db: Db):
    payment = svc.bounce_cheque(db, ctx.organization_id, payment_id, ctx.user_id, body.reason)
    db.commit()
    return payment


# -- deposits and position ------------------------------------------------------------------

@router.post("/cash-deposits", response_model=DepositOut, status_code=201)
def record_deposit(body: DepositCreate, ctx: Finance, db: Db):
    deposit = svc.record_deposit(db, ctx.organization_id, amount_paise=body.amount_paise,
                                 deposited_on=body.deposited_on, reference=body.reference,
                                 account_identifier=body.account_identifier,
                                 actor_id=ctx.user_id, note=body.note)
    db.commit()
    return deposit


@router.get("/cash-deposits", response_model=dict)
def list_deposits(ctx: Member, db: Db, status: str | None = None, cursor: str | None = None,
                  limit: int = Limit):
    stmt = select(CashDeposit).where(CashDeposit.organization_id == ctx.organization_id)
    if status:
        stmt = stmt.where(CashDeposit.status == status)
    rows, next_cursor = paginate(db, stmt, CashDeposit, cursor, limit)
    return {"items": [DepositOut.model_validate(r).model_dump(mode="json") for r in rows],
            "next_cursor": next_cursor}


@router.post("/cash-deposits/{deposit_id}/match", response_model=DepositOut)
def match_deposit(deposit_id: UUID, body: DepositMatch, ctx: Finance, db: Db):
    deposit = svc.match_deposit(db, ctx.organization_id, deposit_id, body.bank_transaction_id,
                                ctx.user_id)
    db.commit()
    return deposit


@router.post("/cash-deposits/{deposit_id}/reverse", response_model=DepositOut)
def reverse_deposit(deposit_id: UUID, body: Reason, ctx: Manager, db: Db):
    deposit = svc.reverse_deposit(db, ctx.organization_id, deposit_id, ctx.user_id, body.reason)
    db.commit()
    return deposit


@router.get("/cash/position", response_model=dict)
def cash_position(ctx: Member, db: Db):
    """Physical cash only; bank balances come from imported statements."""
    return svc.cash_position(db, ctx.organization_id)


@router.get("/cash/ledger", response_model=dict)
def cash_ledger(ctx: Member, db: Db, cursor: str | None = None, limit: int = Limit):
    stmt = select(CashLedgerEntry).where(CashLedgerEntry.organization_id == ctx.organization_id)
    rows, next_cursor = paginate(db, stmt, CashLedgerEntry, cursor, limit)
    return {"items": [CashLedgerOut.model_validate(r).model_dump(mode="json") for r in rows],
            "next_cursor": next_cursor}
