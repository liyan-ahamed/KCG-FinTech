"""SIMULATED invoice financing assistance. CashBridge is not a lender; nothing here contacts a
lender, assesses credit or moves money."""

from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select

from app.api.dependencies import DB, OrgContext, org_member
from app.api.v1.resolution_common import Limit, paginate, staff_actor
from app.core import roles
from app.models import FinancingRequest
from app.schemas.finance import (
    FinancingClose,
    FinancingOfferSelect,
    FinancingRequestCreate,
    FinancingRequestDetail,
    FinancingRequestResponse,
)
from app.schemas.resolution import Page
from app.services.finance import financing

router = APIRouter(prefix="/organizations/{org_id}/finance/financing",
                   tags=["financing-simulation"])
Reader = Annotated[OrgContext, Depends(org_member(*roles.READ))]
Finance = Annotated[OrgContext, Depends(org_member(*roles.FINANCE))]


@router.get("/candidates")
def financing_candidates(ctx: Reader, db: DB, include_ineligible: bool = False):
    """Invoices that pass the prototype screening rules, with document completeness."""
    return {"items": financing.candidates(db, ctx.organization_id,
                                          include_ineligible=include_ineligible),
            "rules": {"max_overdue_days": financing.MAX_OVERDUE_DAYS,
                      "max_days_to_due": financing.MAX_DAYS_TO_DUE,
                      "min_outstanding_paise": financing.MIN_OUTSTANDING_PAISE,
                      "excluded": ["disputed", "void (cancelled)", "fully paid", "draft",
                                   "payable", "active payment agreement",
                                   "already in an active simulated request"]},
            "simulated": True, "disclaimer": financing.DISCLAIMER}


@router.get("/profiles")
def financing_profiles(ctx: Reader):
    return {"profiles": [p.__dict__ for p in financing.PROFILES],
            "collection_buffer_days": financing.COLLECTION_BUFFER_DAYS,
            "simulated": True, "disclaimer": financing.DISCLAIMER}


@router.post("/requests", response_model=FinancingRequestDetail, status_code=201)
def create_financing_request(body: FinancingRequestCreate, ctx: Finance, db: DB):
    request = financing.create_request(db, ctx.organization_id, staff_actor(ctx),
                                       body.invoice_id, body.requested_paise)
    db.commit()
    return financing.request_view(db, request)


@router.get("/requests", response_model=Page[FinancingRequestResponse])
def list_financing_requests(ctx: Reader, db: DB,
                            status: Annotated[list[Literal[
                                "draft", "offers_generated", "offer_selected",
                                "simulated_submitted", "withdrawn", "closed"]] | None,
                                Query()] = None,
                            invoice_id: UUID | None = None, cursor: str | None = None,
                            limit: int = Limit):
    statement = select(FinancingRequest).where(
        FinancingRequest.organization_id == ctx.organization_id)
    if status:
        statement = statement.where(FinancingRequest.status.in_(status))
    if invoice_id:
        statement = statement.where(FinancingRequest.invoice_id == invoice_id)
    items, next_cursor = paginate(db, statement, FinancingRequest, cursor, limit)
    return {"items": items, "next_cursor": next_cursor}


@router.get("/requests/{request_id}", response_model=FinancingRequestDetail)
def get_financing_request(request_id: UUID, ctx: Reader, db: DB):
    return financing.request_view(db, financing.get_request(db, ctx.organization_id,
                                                            request_id))


@router.post("/requests/{request_id}/offers", response_model=FinancingRequestDetail)
def generate_financing_offers(request_id: UUID, ctx: Finance, db: DB):
    financing.generate_offers(db, ctx.organization_id, request_id, staff_actor(ctx))
    db.commit()
    return financing.request_view(db, financing.get_request(db, ctx.organization_id,
                                                            request_id))


@router.post("/requests/{request_id}/select-offer", response_model=FinancingRequestDetail)
def select_financing_offer(request_id: UUID, body: FinancingOfferSelect, ctx: Finance, db: DB):
    request = financing.select_offer(db, ctx.organization_id, request_id, body.offer_id,
                                     staff_actor(ctx))
    db.commit()
    return financing.request_view(db, request)


@router.post("/requests/{request_id}/submit-simulation", response_model=FinancingRequestDetail)
def submit_financing_simulation(request_id: UUID, ctx: Finance, db: DB):
    request = financing.submit_simulation(db, ctx.organization_id, request_id, staff_actor(ctx))
    db.commit()
    return financing.request_view(db, request)


@router.post("/requests/{request_id}/withdraw", response_model=FinancingRequestDetail)
def withdraw_financing_request(request_id: UUID, body: FinancingClose, ctx: Finance, db: DB):
    request = financing.finish(db, ctx.organization_id, request_id, staff_actor(ctx),
                               "withdrawn", body.reason)
    db.commit()
    return financing.request_view(db, request)


@router.post("/requests/{request_id}/close", response_model=FinancingRequestDetail)
def close_financing_request(request_id: UUID, body: FinancingClose, ctx: Finance, db: DB):
    request = financing.finish(db, ctx.organization_id, request_id, staff_actor(ctx), "closed",
                               body.reason)
    db.commit()
    return financing.request_view(db, request)
