"""Payments made outside Razorpay: customer reporting (portal) and accountant verification.

Submitting a screenshot or reference never changes a balance. Verification requires an
imported bank credit; only then is a confirmed payment booked and allocated.
"""

from datetime import date
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, Response, UploadFile
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.dependencies import OrgContext, PortalCustomerContext, org_member, portal_customer
from app.api.v1.resolution_common import Limit, paginate, read_upload
from app.core import roles
from app.db.session import get_db
from app.models import Customer, ExternalPaymentSubmission, FinancialDocument
from app.schemas.reconciliation import (
    BankTransactionOut,
    CandidateTxnOut,
    ExternalMethod,
    PortalSubmissionOut,
    Reason,
    StaffSubmissionCreate,
    SubmissionDetail,
    SubmissionOut,
    VerifySubmission,
)
from app.services import external_payments as svc
from app.services.common import BadRequest, NotFound
from app.services.documents import read_document, store_document
from app.services.portal import portal_invoice

router = APIRouter(prefix="/organizations/{org_id}/payment-submissions",
                   tags=["external payments"])
portal_router = APIRouter(prefix="/portal", tags=["customer-portal"])
Db = Annotated[Session, Depends(get_db)]
Member = Annotated[OrgContext, Depends(org_member(*roles.READ))]
Writer = Annotated[OrgContext, Depends(org_member(*roles.WRITE))]
Finance = Annotated[OrgContext, Depends(org_member(*roles.FINANCE))]
Portal = Annotated[PortalCustomerContext, Depends(portal_customer)]


@router.get("", response_model=dict)
def list_submissions(ctx: Member, db: Db, status: str | None = None,
                     customer_id: UUID | None = None, cursor: str | None = None,
                     limit: int = Limit):
    stmt = select(ExternalPaymentSubmission).where(
        ExternalPaymentSubmission.organization_id == ctx.organization_id)
    if status:
        stmt = stmt.where(ExternalPaymentSubmission.status == status)
    if customer_id:
        stmt = stmt.where(ExternalPaymentSubmission.customer_id == customer_id)
    rows, next_cursor = paginate(db, stmt, ExternalPaymentSubmission, cursor, limit)
    return {"items": [SubmissionOut.model_validate(r).model_dump(mode="json") for r in rows],
            "next_cursor": next_cursor}


@router.post("", response_model=SubmissionOut, status_code=201)
def staff_submission(body: StaffSubmissionCreate, ctx: Writer, db: Db):
    """Staff record a customer's reported payment (e.g. phone call); still pending."""
    if not db.scalar(select(Customer.id).where(Customer.organization_id == ctx.organization_id,
                                               Customer.id == body.customer_id)):
        raise NotFound("Customer not found")
    submission = svc.submit(db, ctx.organization_id, body.customer_id,
                            invoice_id=body.invoice_id, method=body.method,
                            amount_paise=body.amount_paise, paid_on=body.paid_on,
                            reference=body.reference, payer_name=body.payer_name,
                            note=body.note, submitted_by_type="staff",
                            submitted_by_user_id=ctx.user_id)
    db.commit()
    return submission


@router.get("/{submission_id}", response_model=SubmissionDetail)
def get_submission(submission_id: UUID, ctx: Member, db: Db):
    submission = svc.get(db, ctx.organization_id, submission_id)
    candidates = svc.candidate_transactions(db, submission) \
        if submission.status == "pending" else []
    return SubmissionDetail(submission=SubmissionOut.model_validate(submission),
                            candidate_transactions=[
                                CandidateTxnOut(transaction=BankTransactionOut.model_validate(t),
                                                reasons=reasons)
                                for t, reasons in candidates])


@router.get("/{submission_id}/evidence")
def submission_evidence(submission_id: UUID, ctx: Member, db: Db):
    submission = svc.get(db, ctx.organization_id, submission_id)
    if submission.document_id is None:
        raise NotFound("No supporting receipt was uploaded")
    document = db.scalar(select(FinancialDocument).where(
        FinancialDocument.organization_id == ctx.organization_id,
        FinancialDocument.id == submission.document_id))
    return Response(content=read_document(db, document), media_type=document.content_type,
                    headers={"Content-Disposition": f'attachment; filename="{document.filename}"',
                             "X-Content-Type-Options": "nosniff"})


@router.post("/{submission_id}/verify", response_model=SubmissionOut)
def verify_submission(submission_id: UUID, body: VerifySubmission, ctx: Finance, db: Db):
    submission, _, _ = svc.verify(db, ctx.organization_id, submission_id,
                                  bank_transaction_id=body.bank_transaction_id,
                                  actor_id=ctx.user_id, allocations=body.allocations,
                                  acknowledge_differences=body.acknowledge_differences,
                                  note=body.note)
    db.commit()
    return submission


@router.post("/{submission_id}/reject", response_model=SubmissionOut)
def reject_submission(submission_id: UUID, body: Reason, ctx: Finance, db: Db):
    submission = svc.reject(db, ctx.organization_id, submission_id, ctx.user_id, body.reason)
    db.commit()
    return submission


# -- customer portal ------------------------------------------------------------------------

@portal_router.post("/invoices/{invoice_id}/external-payments",
                    response_model=PortalSubmissionOut, status_code=201)
def portal_report_payment(invoice_id: UUID, ctx: Portal, db: Db,
                          method: Annotated[ExternalMethod, Form()],
                          amount_paise: Annotated[int, Form(gt=0, le=10**12)],
                          paid_on: Annotated[date, Form()],
                          reference: Annotated[str, Form(min_length=6, max_length=100)],
                          payer_name: Annotated[str | None, Form(max_length=200)] = None,
                          note: Annotated[str | None, Form(max_length=1000)] = None,
                          receipt: Annotated[UploadFile | None, File()] = None):
    """Report a Google Pay / PhonePe / UPI / NEFT / RTGS / IMPS / cheque payment.

    The invoice balance does not change until the supplier verifies the funds in its bank.
    """
    portal_invoice(db, ctx.organization_id, ctx.customer_id, ctx.invoice_id, invoice_id,
                   writable=True)
    document_id = None
    if receipt is not None and receipt.filename:
        content = read_upload(receipt)
        document = store_document(db, ctx.organization_id, invoice_id, receipt.filename,
                                  receipt.content_type or "", content, source="customer",
                                  uploaded_by=None, document_type="payment_receipt",
                                  allowed=svc.EVIDENCE_TYPES)
        document_id = document.id
    submission = svc.submit(db, ctx.organization_id, ctx.customer_id, invoice_id=invoice_id,
                            method=method, amount_paise=amount_paise, paid_on=paid_on,
                            reference=reference, payer_name=payer_name, note=note,
                            submitted_by_type="customer", document_id=document_id)
    db.commit()
    return submission


@portal_router.get("/external-payments", response_model=list[PortalSubmissionOut])
def portal_list_reports(ctx: Portal, db: Db):
    stmt = select(ExternalPaymentSubmission).where(
        ExternalPaymentSubmission.organization_id == ctx.organization_id,
        ExternalPaymentSubmission.customer_id == ctx.customer_id)
    if ctx.invoice_id is not None:
        stmt = stmt.where(ExternalPaymentSubmission.invoice_id == ctx.invoice_id)
    return list(db.scalars(stmt.order_by(ExternalPaymentSubmission.created_at.desc())
                           .limit(200)))


@portal_router.post("/external-payments/{submission_id}/withdraw",
                    response_model=PortalSubmissionOut)
def portal_withdraw_report(submission_id: UUID, ctx: Portal, db: Db):
    submission = svc.get(db, ctx.organization_id, submission_id)
    if ctx.invoice_id is not None and submission.invoice_id != ctx.invoice_id:
        raise NotFound("Payment submission not found")
    if submission.customer_id != ctx.customer_id:
        raise NotFound("Payment submission not found")
    if submission.submitted_by_type != "customer":
        raise BadRequest("Only customer-reported payments can be withdrawn here")
    submission = svc.cancel_by_customer(db, ctx.organization_id, ctx.customer_id,
                                        submission_id)
    db.commit()
    return submission
