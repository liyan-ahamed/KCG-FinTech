"""Business financial dashboard: one aggregation over the organization's real records."""

from datetime import UTC, date, datetime, timedelta
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import Dispute, FinancialObligation, Invoice
from app.services.finance import positions, projection, reports
from app.services.finance.receivables import (
    UNRESOLVED_DISPUTE_STATUSES,
    ageing,
    open_invoices,
)

TOP = 10
PRIORITY_ORDER = {"urgent": 0, "high": 1, "medium": 2, "low": 3}


def _obligations(session: Session, organization_id: UUID, today: date, until: date) -> dict:
    events, _, _ = projection.collect_events(session, organization_id, today, until)
    outflows = [e for e in events if e.amount_paise < 0 and e.date <= until]
    items = [{"source_type": e.source_type, "source_id": e.source_id, "label": e.label,
              "category": e.category, "due_date": e.nominal_date, "projected_date": e.date,
              "amount_paise": -e.amount_paise, "is_overdue": bool(e.nominal_date
                                                                  and e.nominal_date < today),
              "counterparty": e.counterparty} for e in sorted(outflows, key=lambda e: e.date)]
    by_category: dict[str, int] = {}
    for item in items:
        by_category[item["category"]] = by_category.get(item["category"], 0) \
            + item["amount_paise"]
    return {"until": until, "count": len(items),
            "total_paise": sum(i["amount_paise"] for i in items),
            "by_category": [{"category": k, "amount_paise": v}
                            for k, v in sorted(by_category.items())],
            "items": items[:TOP]}


def build(session: Session, organization_id: UUID, *, today: date, date_from: date,
          date_to: date, horizon_days: int, min_balance_paise: int = 0) -> dict:
    now = datetime.now(UTC)
    bank = positions.bank_cash(session, organization_id, now)
    cash = positions.physical_cash(session, organization_id, now)
    gateway = positions.unsettled_gateway(session, organization_id)
    receivables = open_invoices(session, organization_id, "receivable")
    payables = open_invoices(session, organization_id, "payable")
    overdue = [i for i in receivables if i.is_overdue(today)]
    partial = [i for i in receivables if i.payment_status == "partially_paid"]
    until = today + timedelta(days=horizon_days)

    commitments = reports.commitments(session, organization_id, today - timedelta(days=365),
                                      until, today)
    upcoming = [c for c in commitments["items"]
                if c["status"] in ("pending", "partially_paid") and c["due_date"] >= today]
    missed = [c for c in commitments["items"] if c["status"] == "missed"]

    disputes = list(session.execute(
        select(Dispute, Invoice.number).join(
            Invoice, (Invoice.organization_id == Dispute.organization_id)
            & (Invoice.id == Dispute.invoice_id))
        .where(Dispute.organization_id == organization_id,
               Dispute.status.in_(UNRESOLVED_DISPUTE_STATUSES))
        .order_by(Dispute.created_at)))
    disputes.sort(key=lambda row: (PRIORITY_ORDER.get(row[0].priority, 9), row[0].created_at))
    unmatched = reports.unmatched_transactions(session, organization_id, TOP)
    forecast = projection.project(session, organization_id, horizon_days=horizon_days,
                                  min_balance_paise=min_balance_paise)
    shortages = []
    for name, result in forecast["scenarios"].items():
        if result["earliest_shortage_date"] is not None:
            shortages.append({"scenario": name, "date": result["earliest_shortage_date"],
                              "shortage_amount_paise": result["shortage_amount_paise"],
                              "lowest_balance_paise": result["lowest_balance_paise"],
                              "lowest_balance_date": result["lowest_balance_date"]})
    obligations = _obligations(session, organization_id, today, until)
    obligation_count = session.scalar(select(func.count(FinancialObligation.id)).where(
        FinancialObligation.organization_id == organization_id,
        FinancialObligation.status == "planned")) or 0

    tasks = _tasks(overdue, missed, disputes, unmatched, shortages, bank, cash, today)
    expected = forecast["scenarios"]["expected"]
    weekly = []
    for row in expected["timeline"]:
        if (row["date"] - today).days % 7 == 0 or row["date"] == expected["end_date"]:
            weekly.append({"date": row["date"], "closing_paise": row["closing_paise"],
                           "confirmed_closing_paise": row["confirmed_closing_paise"]})
    return {
        "generated_at": now, "as_of_date": today,
        "period": {"date_from": date_from, "date_to": date_to},
        "horizon_days": horizon_days,
        "cash": {
            "bank": bank.as_dict(), "physical_cash": cash.as_dict(),
            "unsettled_gateway": {k: v for k, v in gateway.as_dict().items() if k != "accounts"}
            | {"payment_count": len(gateway.accounts)},
            "deposits_in_transit": {k: v for k, v in positions.deposits_in_transit(
                session, organization_id).as_dict().items() if k != "accounts"},
            "confirmed_cash_paise": bank.amount_paise + cash.amount_paise,
            "note": "Confirmed cash = verified bank balance + physical cash. Unsettled gateway "
                    "funds, deposits in transit, receivables and commitments are shown "
                    "separately and never added.",
        },
        "receivables": {"outstanding_paise": sum(i.outstanding_paise for i in receivables),
                        "invoice_count": len(receivables),
                        "overdue_paise": sum(i.outstanding_paise for i in overdue),
                        "overdue_count": len(overdue),
                        "partially_paid_paise": sum(i.outstanding_paise for i in partial),
                        "partially_paid_count": len(partial),
                        "ageing": ageing(receivables, today)["buckets"]},
        "payables": {"outstanding_paise": sum(i.outstanding_paise for i in payables),
                     "invoice_count": len(payables),
                     "overdue_paise": sum(i.outstanding_paise for i in payables
                                          if i.is_overdue(today)),
                     "ageing": ageing(payables, today)["buckets"],
                     "planned_obligation_count": int(obligation_count)},
        "overdue_invoices": [i.as_dict(today) for i in sorted(
            overdue, key=lambda i: (-i.outstanding_paise, i.number))[:TOP]],
        "partially_paid_invoices": [i.as_dict(today) for i in partial[:TOP]],
        "upcoming_obligations": obligations,
        "upcoming_customer_commitments": {
            "count": len(upcoming), "total_remaining_paise": sum(c["remaining_paise"]
                                                                 for c in upcoming),
            "items": upcoming[:TOP]},
        "missed_instalments": {"count": len(missed),
                               "total_remaining_paise": sum(c["remaining_paise"] for c in missed),
                               "items": missed[:TOP]},
        "unresolved_disputes": {
            "count": len(disputes),
            "disputed_amount_paise": sum(d.disputed_amount_paise or 0 for d, _ in disputes),
            "items": [{"dispute_id": d.id, "invoice_id": d.invoice_id, "invoice_number": n,
                       "status": d.status, "priority": d.priority, "category": d.category,
                       "disputed_amount_paise": d.disputed_amount_paise,
                       "opened_at": d.created_at} for d, n in disputes[:TOP]]},
        "unmatched_bank_transactions": unmatched,
        "recent_verified_payments": reports.recent_verified_payments(
            session, organization_id, date_from, date_to, TOP),
        "collections_in_period": {k: v for k, v in reports.collections(
            session, organization_id, date_from, date_to).items() if k != "by_day"},
        "potential_cash_shortages": shortages,
        "charts": {
            "cash_projection_expected": weekly,
            "receivables_ageing": ageing(receivables, today)["buckets"],
            "collections_by_day": reports.collections(session, organization_id, date_from,
                                                      date_to)["by_day"],
        },
        "action_items": tasks,
        "warnings": forecast["warnings"],
    }


def _tasks(overdue, missed, disputes, unmatched, shortages, bank, cash, today) -> list[dict]:
    tasks = []
    for shortage in shortages:
        if shortage["scenario"] == "expected":
            tasks.append({"priority": "urgent", "type": "cash_shortage",
                          "title": f"Projected cash shortage on {shortage['date'].isoformat()}",
                          "detail": "Review Working Capital Rescue options.",
                          "amount_paise": shortage["shortage_amount_paise"],
                          "link": {"endpoint": "finance/rescue"}})
    if not bank.available:
        tasks.append({"priority": "high", "type": "record_bank_balance",
                      "title": "Record a verified bank balance",
                      "detail": "Projections start from zero until a balance is recorded.",
                      "amount_paise": None, "link": {"endpoint": "finance/cash-balances"}})
    elif bank.as_of and (today - bank.as_of.date()).days > 7:
        tasks.append({"priority": "medium", "type": "stale_bank_balance",
                      "title": "Bank balance information is more than 7 days old",
                      "detail": f"Last verified data: {bank.as_of.date().isoformat()}",
                      "amount_paise": None, "link": {"endpoint": "finance/cash-balances"}})
    for invoice in sorted(overdue, key=lambda i: -i.outstanding_paise)[:5]:
        tasks.append({"priority": "high" if invoice.days_past_due(today) > 30 else "medium",
                      "type": "follow_up_overdue",
                      "title": f"Follow up overdue invoice {invoice.number}",
                      "detail": f"{invoice.party_name}, {invoice.days_past_due(today)} days "
                                "overdue", "amount_paise": invoice.outstanding_paise,
                      "link": {"invoice_id": invoice.id}})
    for item in missed[:5]:
        tasks.append({"priority": "high", "type": "missed_instalment",
                      "title": f"Missed instalment on {item['invoice_number']}",
                      "detail": f"{item['customer_name']}, due {item['due_date'].isoformat()}",
                      "amount_paise": item["remaining_paise"],
                      "link": {"invoice_id": item["invoice_id"],
                               "agreement_id": item["agreement_id"]}})
    for dispute, number in disputes[:5]:
        tasks.append({"priority": dispute.priority if dispute.priority != "low" else "medium",
                      "type": "resolve_dispute", "title": f"Resolve dispute on {number}",
                      "detail": dispute.category.replace("_", " "),
                      "amount_paise": dispute.disputed_amount_paise,
                      "link": {"dispute_id": dispute.id}})
    if unmatched["count"]:
        tasks.append({"priority": "medium", "type": "reconcile_bank",
                      "title": f"Reconcile {unmatched['count']} unmatched bank transactions",
                      "detail": "Unmatched credits may be unrecorded customer payments.",
                      "amount_paise": unmatched["credits_paise"],
                      "link": {"endpoint": "reconciliation"}})
    tasks.sort(key=lambda t: (PRIORITY_ORDER.get(t["priority"], 9), t["type"]))
    return tasks
