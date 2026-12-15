"""Bank statement import and reconciliation APIs (staff only).

Reads: every member. Imports, recommendations and confirmations: finance roles
(owner, admin, accountant). Reversals: owner/admin. Recommendations never write balances.
"""

import json
from datetime import datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, File, Form, HTTPException, Query, UploadFile
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.dependencies import OrgContext, org_member
from app.api.v1.resolution_common import Limit, paginate
from app.core import roles
from app.core.config import get_settings
from app.db.session import get_db
from app.integrations import ml_matching, ocr
from app.integrations import similarity as sim
from app.models import BankStatementImport, BankTransaction, ReconciliationDecision
from app.schemas.reconciliation import (
    BankTransactionOut,
    ConfirmMatch,
    ConfirmResult,
    DecisionOut,
    Reason,
    Reclassify,
    RecommendationOut,
    RejectRecommendation,
    SettlementLink,
    StatementImportOut,
    StatementImportResult,
    TransactionDetail,
)
from app.services import bank_import
from app.services import reconciliation as svc
from app.services.common import NotFound

router = APIRouter(prefix="/organizations/{org_id}", tags=["reconciliation"])
Db = Annotated[Session, Depends(get_db)]
Member = Annotated[OrgContext, Depends(org_member(*roles.READ))]
Finance = Annotated[OrgContext, Depends(org_member(*roles.FINANCE))]
Manager = Annotated[OrgContext, Depends(org_member(*roles.MANAGE))]


def _read_statement(file: UploadFile) -> bytes:
    limit = get_settings().max_statement_upload_bytes
    content = file.file.read(limit + 1)
    if len(content) > limit:
        raise HTTPException(status_code=413, detail="Statement exceeds the size limit")
    return content


@router.post("/bank-statements", response_model=StatementImportResult, status_code=201)
def upload_statement(ctx: Finance, db: Db, file: Annotated[UploadFile, File()],
                     column_mapping: Annotated[str | None, Form(max_length=4000)] = None,
                     account_identifier: Annotated[str, Form(max_length=64)] = ""):
    """CSV upload. `column_mapping` is a JSON object (see ColumnMapping); omitted, common
    Indian bank headers are detected. Re-uploading the same file is a no-op."""
    mapping = None
    if column_mapping:
        try:
            mapping = bank_import.ColumnMapping.model_validate(json.loads(column_mapping))
        except (ValueError, ValidationError) as exc:
            raise HTTPException(status_code=422, detail=f"Invalid column_mapping: {exc}"[:300])
    outcome = bank_import.import_statement(db, ctx.organization_id, ctx.user_id,
                                           file.filename or "statement.csv",
                                           file.content_type or "text/csv",
                                           _read_statement(file), mapping, account_identifier)
    db.commit()
    return StatementImportResult(statement=StatementImportOut.model_validate(outcome.statement),
                                 duplicate_file=outcome.duplicate_file,
                                 warnings=outcome.warnings)


@router.get("/bank-statements", response_model=dict)
def list_statements(ctx: Member, db: Db, cursor: str | None = None, limit: int = Limit):
    stmt = select(BankStatementImport).where(
        BankStatementImport.organization_id == ctx.organization_id)
    rows, next_cursor = paginate(db, stmt, BankStatementImport, cursor, limit)
    return {"items": [StatementImportOut.model_validate(r).model_dump(mode="json")
                      for r in rows], "next_cursor": next_cursor}


@router.get("/bank-statements/{import_id}", response_model=StatementImportOut)
def get_statement(import_id: UUID, ctx: Member, db: Db):
    statement = db.scalar(select(BankStatementImport).where(
        BankStatementImport.organization_id == ctx.organization_id,
        BankStatementImport.id == import_id))
    if statement is None:
        raise NotFound("Statement import not found")
    return statement


@router.get("/bank-transactions", response_model=dict)
def list_transactions(ctx: Member, db: Db, status: str | None = None,
                      classification: str | None = None, import_id: UUID | None = None,
                      needs_review: bool = Query(default=False, description="Open customer "
                                                 "receipts only"),
                      cursor: str | None = None, limit: int = Limit):
    stmt = select(BankTransaction).where(BankTransaction.organization_id == ctx.organization_id)
    if needs_review:
        stmt = stmt.where(BankTransaction.classification == "customer_receipt",
                          BankTransaction.status.in_(svc.OPEN_STATUSES))
    if status:
        stmt = stmt.where(BankTransaction.status == status)
    if classification:
        stmt = stmt.where(BankTransaction.classification == classification)
    if import_id:
        stmt = stmt.where(BankTransaction.import_id == import_id)
    rows, next_cursor = paginate(db, stmt, BankTransaction, cursor, limit)
    return {"items": [BankTransactionOut.model_validate(r).model_dump(mode="json")
                      for r in rows], "next_cursor": next_cursor}


def _detail(db: Session, ctx: OrgContext, txn: BankTransaction) -> TransactionDetail:
    payment = svc.payment_for(db, txn)
    rec = svc.latest_recommendation(db, ctx.organization_id, txn.id)
    decisions = db.scalars(select(ReconciliationDecision).where(
        ReconciliationDecision.organization_id == ctx.organization_id,
        ReconciliationDecision.transaction_id == txn.id)
        .order_by(ReconciliationDecision.created_at)).all()
    return TransactionDetail(
        transaction=BankTransactionOut.model_validate(txn),
        remaining_paise=svc.remaining_paise(db, txn) if txn.direction == "credit" else 0,
        payment_id=payment.id if payment else None,
        latest_recommendation=RecommendationOut.model_validate(rec) if rec else None,
        decisions=[DecisionOut.model_validate(d) for d in decisions])


@router.get("/bank-transactions/{transaction_id}", response_model=TransactionDetail)
def get_transaction(transaction_id: UUID, ctx: Member, db: Db):
    return _detail(db, ctx, svc.get_transaction(db, ctx.organization_id, transaction_id))


@router.post("/bank-transactions/{transaction_id}/reclassify",
             response_model=BankTransactionOut)
def reclassify(transaction_id: UUID, body: Reclassify, ctx: Finance, db: Db):
    txn = svc.reclassify(db, ctx.organization_id, transaction_id, body.classification,
                         ctx.user_id, body.reason)
    db.commit()
    return txn


@router.post("/bank-transactions/{transaction_id}/recommendations",
             response_model=RecommendationOut, status_code=201)
def create_recommendation(transaction_id: UUID, ctx: Finance, db: Db):
    """Rank candidate invoices with the ML model, or the rule-based engine as fallback."""
    rec = svc.recommend(db, ctx.organization_id, transaction_id, ctx.user_id)
    db.commit()
    return rec


@router.get("/bank-transactions/{transaction_id}/recommendations",
            response_model=list[RecommendationOut])
def list_recommendations(transaction_id: UUID, ctx: Member, db: Db):
    from app.models import ReconciliationRecommendation as Rec
    svc.get_transaction(db, ctx.organization_id, transaction_id)
    return list(db.scalars(select(Rec).where(Rec.organization_id == ctx.organization_id,
                                             Rec.transaction_id == transaction_id)
                           .order_by(Rec.created_at.desc()).limit(50)))


@router.post("/bank-transactions/{transaction_id}/confirm", response_model=ConfirmResult)
def confirm_match(transaction_id: UUID, body: ConfirmMatch, ctx: Finance, db: Db):
    """Accountant confirmation. Accepting the top recommendation is labelled 'confirmed';
    anything else 'corrected'. Ambiguous recommendations need acknowledge_ambiguity."""
    payment, decision = svc.confirm(
        db, ctx.organization_id, transaction_id, allocations=body.allocations,
        actor_id=ctx.user_id, customer_id=body.customer_id,
        recommendation_id=body.recommendation_id,
        acknowledge_ambiguity=body.acknowledge_ambiguity, reason=body.reason)
    db.commit()
    txn = svc.get_transaction(db, ctx.organization_id, transaction_id)
    return ConfirmResult(transaction=BankTransactionOut.model_validate(txn),
                         payment_id=payment.id, decision=DecisionOut.model_validate(decision),
                         unapplied_paise=svc.remaining_paise(db, txn))


@router.post("/bank-transactions/{transaction_id}/reject-recommendation",
             response_model=DecisionOut)
def reject_recommendation(transaction_id: UUID, body: RejectRecommendation, ctx: Finance,
                          db: Db):
    decision = svc.reject(db, ctx.organization_id, transaction_id, body.recommendation_id,
                          ctx.user_id, body.reason)
    db.commit()
    return decision


@router.post("/bank-transactions/{transaction_id}/no-match", response_model=DecisionOut)
def no_match(transaction_id: UUID, body: Reason, ctx: Finance, db: Db):
    decision = svc.mark_no_match(db, ctx.organization_id, transaction_id, ctx.user_id,
                                 body.reason)
    db.commit()
    return decision


@router.post("/bank-transactions/{transaction_id}/reopen", response_model=BankTransactionOut)
def reopen(transaction_id: UUID, body: Reason, ctx: Finance, db: Db):
    txn = svc.reopen(db, ctx.organization_id, transaction_id, ctx.user_id, body.reason)
    db.commit()
    return txn


@router.post("/bank-transactions/{transaction_id}/reverse", response_model=DecisionOut)
def reverse(transaction_id: UUID, body: Reason, ctx: Manager, db: Db):
    """Owner/admin correction: allocations reversed, payment cancelled, credit reopened."""
    decision = svc.reverse(db, ctx.organization_id, transaction_id, ctx.user_id, body.reason)
    db.commit()
    return decision


@router.post("/bank-transactions/{transaction_id}/gateway-settlement",
             response_model=BankTransactionOut)
def link_settlement(transaction_id: UUID, body: SettlementLink, ctx: Finance, db: Db):
    """Link a Razorpay settlement credit to the captured payments it pays out."""
    svc.link_gateway_settlement(db, ctx.organization_id, transaction_id, body.payment_ids,
                                ctx.user_id, body.note)
    db.commit()
    return svc.get_transaction(db, ctx.organization_id, transaction_id)


@router.post("/reconciliation/recommend-open", response_model=dict)
def recommend_open(ctx: Finance, db: Db, limit: int = Query(default=25, ge=1, le=100)):
    """Batch: recommend for open customer receipts that have no active recommendation."""
    from app.models import ReconciliationRecommendation as Rec
    has_active = select(Rec.transaction_id).where(Rec.organization_id == ctx.organization_id,
                                                  Rec.status == "active")
    ids = db.scalars(select(BankTransaction.id).where(
        BankTransaction.organization_id == ctx.organization_id,
        BankTransaction.classification == "customer_receipt",
        BankTransaction.status.in_(("unmatched", "partially_matched")),
        BankTransaction.id.not_in(has_active)).order_by(BankTransaction.booked_at)
        .limit(limit)).all()
    engines: dict[str, int] = {}
    fallback_reasons: set[str] = set()
    for transaction_id in ids:
        rec = svc.recommend(db, ctx.organization_id, transaction_id, ctx.user_id)
        engines[rec.engine] = engines.get(rec.engine, 0) + 1
        if rec.fallback_reason:
            fallback_reasons.add(rec.fallback_reason)
    db.commit()
    return {"processed": len(ids), "by_engine": engines,
            "fallback_reasons": sorted(fallback_reasons)}


@router.get("/reconciliation/engine-status", response_model=dict)
def engine_status(ctx: Member):
    """Honest availability of teammate components and the fallbacks in use."""
    from app.integrations import duplicates, teammate
    detector = teammate.load(get_settings().duplicate_detector_entrypoint)
    return {"reconciliation_model": ml_matching.model_status(),
            "document_extractor": ocr.status(),
            "duplicate_detector": {"configured": bool(
                get_settings().duplicate_detector_entrypoint),
                "available": detector.available, "reason": detector.error,
                "fallback_engine": duplicates.BASELINE_VERSION,
                "similarity_backend": sim.BACKEND}}


@router.get("/reconciliation/feedback", response_model=dict)
def export_feedback(ctx: Finance, db: Db, since: datetime | None = None,
                    limit: int = Query(default=500, ge=1, le=5000)):
    """Labelled confirmations/corrections for model retraining (no balances, no PII beyond
    the bank narration already held)."""
    rows = svc.feedback(db, ctx.organization_id, since=since, limit=limit)
    return {"items": rows, "count": len(rows)}


@router.get("/reconciliation/summary", response_model=dict)
def reconciliation_summary(ctx: Member, db: Db):
    return svc.summary(db, ctx.organization_id)
