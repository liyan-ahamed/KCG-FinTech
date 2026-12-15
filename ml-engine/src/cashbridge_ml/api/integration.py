"""FastAPI router for a host backend to mount with its auth and data providers."""
from __future__ import annotations

import base64
import binascii
import json
from contextlib import asynccontextmanager
from functools import lru_cache
from pathlib import Path
from typing import Literal

import joblib
from fastapi import APIRouter, Depends, FastAPI, HTTPException
from pydantic import BaseModel, Field

from cashbridge_ml.documents.duplicates import DocumentRecord, find_duplicates
from cashbridge_ml.documents.extract import (ExtractedDocument, MAX_DOCUMENT_BYTES,
                                             PaddleAdapter, extract_document)
from cashbridge_ml.reconciliation.allocation import AllocationPlanner
from cashbridge_ml.reconciliation.hybrid import BankTransaction, HybridEngine
from cashbridge_ml.verification.three_way import VerificationInput, verify

ROOT = Path(__file__).resolve().parents[3]
MODEL = ROOT / "models/supervised"
router = APIRouter(prefix="/api/v1/ml", tags=["CashBridge ML"])


class Context(BaseModel):
    business_id: str


def authenticated_context() -> Context:
    """The host backend must override this with JWT/RBAC tenant resolution."""
    raise HTTPException(status_code=503, detail="Authenticated tenant context is not configured")


def reconciliation_engine() -> HybridEngine:
    """The host backend injects its tenant-scoped operational adapter."""
    raise HTTPException(status_code=503, detail="Reconciliation data provider is not configured")


def scoped(transaction: BankTransaction, context: Context):
    if transaction.business_id != context.business_id:
        raise HTTPException(status_code=403, detail="Transaction belongs to another business")


@lru_cache(maxsize=1)
def model_information():
    schema = json.loads((MODEL / "feature_schema.json").read_text())
    config = json.loads((MODEL / "configuration.json").read_text())
    return dict(model_version=config["selected"], feature_schema=schema,
                algorithm="XGBoost CPU", score_calibrated=False)


@router.get("/health")
def health():
    return {"status": "ok"}


@router.get("/model/info")
def info(context: Context = Depends(authenticated_context)):
    return model_information()


@router.get("/model/metrics")
def metrics(context: Context = Depends(authenticated_context)):
    return json.loads((MODEL / "metrics.json").read_text())


@router.post("/reconcile")
def reconcile(transaction: BankTransaction, context: Context = Depends(authenticated_context),
              engine: HybridEngine = Depends(reconciliation_engine)):
    scoped(transaction, context)
    return engine.recommend(transaction)


class BatchRequest(BaseModel):
    transactions: list[BankTransaction] = Field(min_length=1, max_length=50)


@router.post("/reconcile/batch")
def reconcile_batch(request: BatchRequest, context: Context = Depends(authenticated_context),
                    engine: HybridEngine = Depends(reconciliation_engine)):
    for transaction in request.transactions:
        scoped(transaction, context)
    ordered = sorted(request.transactions, key=lambda item: (item.transaction_date, item.transaction_id))
    return {"results": [engine.recommend(transaction) for transaction in ordered]}


@router.post("/allocate")
def allocate(transaction: BankTransaction, context: Context = Depends(authenticated_context),
             engine: HybridEngine = Depends(reconciliation_engine)):
    scoped(transaction, context)
    return AllocationPlanner(engine).recommend(transaction)


class DocumentUpload(BaseModel):
    document_type: Literal["invoice", "purchase_order", "delivery_receipt", "credit_note"]
    media_type: Literal["application/pdf", "image/png", "image/jpeg"]
    contents_base64: str = Field(max_length=14_000_000)


def decode_upload(request: DocumentUpload):
    try:
        content = base64.b64decode(request.contents_base64, validate=True)
    except binascii.Error as exc:
        raise HTTPException(422, "Invalid base64 document") from exc
    if not content or len(content) > MAX_DOCUMENT_BYTES:
        raise HTTPException(413, "Document is empty or exceeds 10 MiB")
    signatures = {"application/pdf": content.startswith(b"%PDF-"),
                  "image/png": content.startswith(b"\x89PNG\r\n\x1a\n"),
                  "image/jpeg": content.startswith(b"\xff\xd8\xff")}
    if not signatures[request.media_type]:
        raise HTTPException(422, "Document content does not match media type")
    return content


@lru_cache(maxsize=1)
def ocr_adapter():
    return PaddleAdapter()


@router.post("/documents/extract")
def extract(request: DocumentUpload, context: Context = Depends(authenticated_context)):
    content = decode_upload(request)
    try:
        return extract_document(content, request.media_type, request.document_type, ocr_adapter())
    except ValueError as exc:
        raise HTTPException(422, str(exc)) from exc
    except RuntimeError as exc:
        raise HTTPException(503, "Document recognition is unavailable") from exc


class DuplicateRecord(BaseModel):
    document_id: str
    business_id: str
    document_type: str
    document: ExtractedDocument
    sha256: str
    paid_paise: int = Field(default=0, ge=0)
    supplier_identifier: str | None = None
    customer_identifier: str | None = None


class DuplicateRequest(BaseModel):
    new: DuplicateRecord
    existing: list[DuplicateRecord] = Field(max_length=100)


@router.post("/documents/duplicates")
def duplicates(request: DuplicateRequest, context: Context = Depends(authenticated_context)):
    if request.new.business_id != context.business_id or any(
            item.business_id != context.business_id for item in request.existing):
        raise HTTPException(403, "Document belongs to another business")
    new = DocumentRecord(**request.new.model_dump(exclude={"document"}),
                         document=request.new.document)
    existing = [DocumentRecord(**item.model_dump(exclude={"document"}), document=item.document)
                for item in request.existing]
    return find_duplicates(new, existing)


@router.post("/documents/verify")
def verify_documents(request: VerificationInput, context: Context = Depends(authenticated_context)):
    if any(document.business_id != context.business_id for document in
           (request.purchase_order, request.delivery_receipt, request.supplier_invoice)):
        raise HTTPException(403, "Document belongs to another business")
    return verify(request)


@asynccontextmanager
async def lifespan(application: FastAPI):
    application.state.model = joblib.load(MODEL / "xgboost.joblib")
    application.state.model_info = model_information()
    yield


app = FastAPI(title="CashBridge ML integration adapter", version="0.1.0", lifespan=lifespan)
app.include_router(router)
