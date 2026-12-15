"""Phase 6 financial intelligence: dashboard, cash balances, obligations, cash flow projections,
Working Capital Rescue and the what-if simulator. Organization-scoped; membership verified in
the database for every request."""

from datetime import UTC, date, datetime, timedelta
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query, Response
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.api.dependencies import DB, OrgContext, org_member
from app.api.v1.resolution_common import Limit, paginate, staff_actor
from app.core import roles
from app.models import BankStatementImport, CashBalanceSnapshot, FinancialObligation
from app.schemas.finance import (
    CashBalanceCreate,
    CashBalanceResponse,
    ObligationCancel,
    ObligationCategory,
    ObligationCreate,
    ObligationResponse,
    ObligationResult,
    ObligationUpdate,
    Scenario,
    SimulationRequest,
)
from app.schemas.resolution import Page
from app.services.common import BadRequest, Conflict, NotFound, audit, business_today
from app.services.finance import dashboard, obligations, positions, projection, rescue, simulator

router = APIRouter(prefix="/organizations/{org_id}/finance", tags=["financial-intelligence"])
Reader = Annotated[OrgContext, Depends(org_member(*roles.READ))]
Finance = Annotated[OrgContext, Depends(org_member(*roles.FINANCE))]
Horizon = Query(default=30, ge=1, le=projection.MAX_HORIZON_DAYS,
                description="Projection horizon in days (7, 15, 30, 60 and 90 are typical)")
MinBalance = Query(default=0, ge=0, le=10**15, description="Shortage threshold in paise")


def period(date_from: date | None, date_to: date | None, default_days: int = 30
           ) -> tuple[date, date]:
    today = business_today()
    date_to = date_to or today
    date_from = date_from or date_to - timedelta(days=default_days - 1)
    if date_from > date_to:
        raise BadRequest("date_from must not be after date_to")
    if (date_to - date_from).days > 366:
        raise BadRequest("Date range cannot exceed 366 days")
    return date_from, date_to


# Dashboard ----------------------------------------------------------------------------------

@router.get("/dashboard")
def get_dashboard(ctx: Reader, db: DB, date_from: date | None = None, date_to: date | None = None,
                  horizon_days: int = Horizon, minimum_balance_paise: int = MinBalance):
    """Aggregated positions, task lists and chart series. Every figure is derived from records."""
    low, high = period(date_from, date_to)
    return dashboard.build(db, ctx.organization_id, today=business_today(), date_from=low,
                           date_to=high, horizon_days=horizon_days,
                           min_balance_paise=minimum_balance_paise)


@router.get("/cash-position")
def cash_position(ctx: Reader, db: DB):
    at = datetime.now(UTC)
    bank = positions.bank_cash(db, ctx.organization_id, at)
    cash = positions.physical_cash(db, ctx.organization_id, at)
    gateway = positions.unsettled_gateway(db, ctx.organization_id)
    return {"generated_at": at, "bank": bank.as_dict(), "physical_cash": cash.as_dict(),
            "unsettled_gateway": gateway.as_dict(),
            "deposits_in_transit": positions.deposits_in_transit(db, ctx.organization_id)
            .as_dict(),
            "confirmed_cash_paise": bank.amount_paise + cash.amount_paise}


# Verified cash balances ---------------------------------------------------------------------

@router.post("/cash-balances", response_model=CashBalanceResponse, status_code=201)
def record_cash_balance(body: CashBalanceCreate, ctx: Finance, db: DB):
    if body.statement_import_id and db.scalar(select(BankStatementImport.id).where(
            BankStatementImport.organization_id == ctx.organization_id,
            BankStatementImport.id == body.statement_import_id)) is None:
        raise NotFound("Bank statement import not found")
    snapshot = CashBalanceSnapshot(organization_id=ctx.organization_id,
                                   recorded_by=ctx.user_id, **body.model_dump())
    db.add(snapshot)
    try:
        db.flush()
    except IntegrityError as exc:
        raise Conflict("A balance for this account at this time is already recorded") from exc
    audit(db, ctx.organization_id, staff_actor(ctx), "cash_balance.recorded", snapshot, None)
    db.commit()
    return snapshot


@router.get("/cash-balances", response_model=Page[CashBalanceResponse])
def list_cash_balances(ctx: Reader, db: DB,
                       kind: Literal["bank", "physical_cash"] | None = None,
                       cursor: str | None = None, limit: int = Limit):
    statement = select(CashBalanceSnapshot).where(
        CashBalanceSnapshot.organization_id == ctx.organization_id)
    if kind:
        statement = statement.where(CashBalanceSnapshot.kind == kind)
    items, next_cursor = paginate(db, statement, CashBalanceSnapshot, cursor, limit)
    return {"items": items, "next_cursor": next_cursor}


# Obligations --------------------------------------------------------------------------------

@router.post("/obligations", response_model=ObligationResult, status_code=201)
def create_obligation(body: ObligationCreate, ctx: Finance, db: DB):
    data = body.model_dump(exclude={"confirm_not_duplicate"})
    obligation, warnings = obligations.create(db, ctx.organization_id, staff_actor(ctx), data,
                                              body.confirm_not_duplicate)
    db.commit()
    return {"obligation": obligation, "warnings": warnings}


@router.get("/obligations", response_model=Page[ObligationResponse])
def list_obligations(ctx: Reader, db: DB,
                     status: Annotated[list[Literal["planned", "paid", "cancelled"]] | None,
                                       Query()] = None,
                     category: Annotated[list[ObligationCategory] | None, Query()] = None,
                     due_from: date | None = None, due_to: date | None = None,
                     cursor: str | None = None, limit: int = Limit):
    statement = select(FinancialObligation).where(
        FinancialObligation.organization_id == ctx.organization_id)
    if status:
        statement = statement.where(FinancialObligation.status.in_(status))
    if category:
        statement = statement.where(FinancialObligation.category.in_(category))
    if due_from:
        statement = statement.where(FinancialObligation.due_date >= due_from)
    if due_to:
        statement = statement.where(FinancialObligation.due_date <= due_to)
    items, next_cursor = paginate(db, statement, FinancialObligation, cursor, limit)
    return {"items": items, "next_cursor": next_cursor}


@router.get("/obligations/{obligation_id}", response_model=ObligationResponse)
def get_obligation(obligation_id: UUID, ctx: Reader, db: DB):
    return obligations.get(db, ctx.organization_id, obligation_id)


@router.patch("/obligations/{obligation_id}", response_model=ObligationResult)
def update_obligation(obligation_id: UUID, body: ObligationUpdate, ctx: Finance, db: DB):
    changes = body.model_dump(exclude_unset=True, exclude={"confirm_not_duplicate"})
    obligation, warnings = obligations.update(db, ctx.organization_id, obligation_id,
                                              staff_actor(ctx), changes,
                                              body.confirm_not_duplicate)
    db.commit()
    return {"obligation": obligation, "warnings": warnings}


@router.post("/obligations/{obligation_id}/mark-paid", response_model=ObligationResponse)
def mark_obligation_paid(obligation_id: UUID, ctx: Finance, db: DB):
    obligation = obligations.mark_paid(db, ctx.organization_id, obligation_id, staff_actor(ctx))
    db.commit()
    return obligation


@router.post("/obligations/{obligation_id}/cancel", response_model=ObligationResponse)
def cancel_obligation(obligation_id: UUID, body: ObligationCancel, ctx: Finance, db: DB):
    obligation = obligations.cancel(db, ctx.organization_id, obligation_id, staff_actor(ctx),
                                    body.reason)
    db.commit()
    return obligation


# Cash flow, rescue and simulation -----------------------------------------------------------

@router.get("/cash-flow")
def cash_flow(ctx: Reader, db: DB, horizon_days: int = Horizon,
              scenario: Annotated[list[Scenario] | None, Query()] = None,
              minimum_balance_paise: int = MinBalance, include_events: bool = False):
    """Dated projections for conservative, expected and optimistic scenarios."""
    return projection.project(db, ctx.organization_id, horizon_days=horizon_days,
                              scenarios=tuple(scenario or projection.SCENARIOS),
                              min_balance_paise=minimum_balance_paise,
                              include_events=include_events)


@router.get("/cash-flow/assumptions")
def cash_flow_assumptions(ctx: Reader):
    return {"general": projection.general_assumptions(),
            "rules": projection.scenario_assumptions(),
            "supported_horizons": list(projection.HORIZONS),
            "max_horizon_days": projection.MAX_HORIZON_DAYS}


@router.get("/rescue")
def working_capital_rescue(ctx: Finance, db: DB, horizon_days: int = Horizon,
                           scenario: Scenario = "expected",
                           minimum_balance_paise: int = MinBalance,
                           discount_bps: int = Query(default=rescue.DEFAULT_DISCOUNT_BPS, ge=1,
                                                     le=rescue.MAX_DISCOUNT_BPS)):
    """Recovery options for the earliest projected shortage. Suggestions only."""
    return rescue.rescue_plan(db, ctx.organization_id, horizon_days=horizon_days,
                              scenario=scenario, min_balance_paise=minimum_balance_paise,
                              discount_bps=discount_bps)


@router.post("/simulations")
def run_simulation(body: SimulationRequest, ctx: Finance, db: DB, response: Response):
    """What-if simulation over real data. Read-only: nothing is written or saved."""
    try:
        result = simulator.simulate(db, ctx.organization_id,
                                    adjustments=[a.model_dump() for a in body.adjustments],
                                    horizon_days=body.horizon_days, scenario=body.scenario,
                                    min_balance_paise=body.minimum_balance_paise)
    finally:
        db.rollback()  # defence in depth: a simulation never commits anything
    response.headers["Cache-Control"] = "no-store"
    return result
