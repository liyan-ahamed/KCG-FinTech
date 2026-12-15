"""Phase 6 reports with optional CSV export (?format=csv)."""

from datetime import date, timedelta
from typing import Annotated, Literal
from uuid import UUID

from fastapi import APIRouter, Depends, Query
from fastapi.responses import Response

from app.api.dependencies import DB, OrgContext, org_member
from app.api.v1.finance import Horizon, MinBalance, period
from app.core import roles
from app.schemas.finance import Scenario
from app.services.common import business_today
from app.services.finance import projection, reports

router = APIRouter(prefix="/organizations/{org_id}/finance/reports", tags=["financial-reports"])
Reader = Annotated[OrgContext, Depends(org_member(*roles.READ))]
Format = Query(default="json", pattern="^(json|csv)$")

AGEING_COLUMNS = ["party_id", "party_name", "total_outstanding_paise", "current_paise",
                  "1_30_paise", "31_60_paise", "61_90_paise", "90_plus_paise"]
INVOICE_COLUMNS = ["invoice_number", "party_name", "issue_date", "due_date", "total_paise",
                   "adjustments_paise", "paid_paise", "outstanding_paise", "payment_status",
                   "days_past_due", "ageing_bucket", "has_unresolved_dispute"]


def csv_response(name: str, rows: list[dict], columns: list[str]) -> Response:
    return Response(content=reports.to_csv(rows, columns), media_type="text/csv",
                    headers={"Content-Disposition": f'attachment; filename="{name}.csv"',
                             "Cache-Control": "no-store"})


def _ageing_rows(report: dict) -> list[dict]:
    return [{**{k: r[k] for k in ("party_id", "party_name", "total_outstanding_paise")},
             **{f"{code}_paise": r[code] for code in ("current", "1_30", "31_60", "61_90",
                                                       "90_plus")}}
            for r in report["by_party"]]


@router.get("/receivables-ageing")
def receivables_ageing(ctx: Reader, db: DB, as_of: date | None = None, format: str = Format):
    report = reports.receivables_ageing(db, ctx.organization_id, as_of or business_today())
    if format == "csv":
        return csv_response("receivables-ageing", _ageing_rows(report), AGEING_COLUMNS)
    return report


@router.get("/payables-ageing")
def payables_ageing(ctx: Reader, db: DB, as_of: date | None = None, format: str = Format):
    report = reports.payables_ageing(db, ctx.organization_id, as_of or business_today())
    if format == "csv":
        return csv_response("payables-ageing", _ageing_rows(report), AGEING_COLUMNS)
    return report


@router.get("/collections")
def collections(ctx: Reader, db: DB, date_from: date | None = None,
                date_to: date | None = None, format: str = Format):
    low, high = period(date_from, date_to)
    report = reports.collections(db, ctx.organization_id, low, high)
    if format == "csv":
        return csv_response("collections", report["by_day"], ["date", "net_collected_paise"])
    return report


@router.get("/reconciliation")
def reconciliation(ctx: Reader, db: DB, date_from: date | None = None,
                   date_to: date | None = None, format: str = Format):
    low, high = period(date_from, date_to)
    report = reports.reconciliation(db, ctx.organization_id, low, high)
    if format == "csv":
        return csv_response("reconciliation", report["bank_transactions_by_status"],
                            ["status", "count", "amount_paise"])
    return report


@router.get("/cash-flow")
def cash_flow_report(ctx: Reader, db: DB, horizon_days: int = Horizon,
                     scenario: Scenario = "expected", minimum_balance_paise: int = MinBalance,
                     format: str = Format):
    report = projection.project(db, ctx.organization_id, horizon_days=horizon_days,
                                scenarios=(scenario,), min_balance_paise=minimum_balance_paise)
    if format == "csv":
        return csv_response(f"cash-flow-{scenario}", report["scenarios"][scenario]["timeline"],
                            ["date", "opening_paise", "settlements_in_paise",
                             "committed_in_paise", "expected_in_paise", "simulated_in_paise",
                             "outflow_paise", "closing_paise", "confirmed_closing_paise",
                             "below_minimum"])
    return report


@router.get("/outstanding-invoices")
def outstanding_invoices(ctx: Reader, db: DB,
                         kind: Literal["receivable", "payable"] = "receivable",
                         overdue_only: bool = False, party_id: UUID | None = None,
                         as_of: date | None = None, format: str = Format):
    report = reports.outstanding_invoices(db, ctx.organization_id, kind,
                                          as_of or business_today(), overdue_only, party_id)
    if format == "csv":
        return csv_response(f"outstanding-{kind}-invoices", report["items"], INVOICE_COLUMNS)
    return report


@router.get("/payment-commitments")
def payment_commitments(ctx: Reader, db: DB, date_from: date | None = None,
                        date_to: date | None = None, format: str = Format):
    today = business_today()
    if date_from is None and date_to is None:
        low, high = period(today - timedelta(days=30), today + timedelta(days=90))
    else:
        low, high = period(date_from, date_to)
    report = reports.commitments(db, ctx.organization_id, low, high, today)
    if format == "csv":
        return csv_response("payment-commitments", report["items"],
                            ["invoice_number", "customer_name", "agreement_kind", "sequence",
                             "due_date", "amount_paise", "paid_paise", "remaining_paise",
                             "status"])
    return report
