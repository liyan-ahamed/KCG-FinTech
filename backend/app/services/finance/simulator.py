"""Financial what-if simulator.

Reads real records once, then applies hypothetical adjustments to an in-memory copy of the
projection events. Nothing is written: no invoice, obligation, agreement or financing record
is created or changed, and simulations are not stored.
"""

from dataclasses import replace
from datetime import date, timedelta
from uuid import UUID

from sqlalchemy.orm import Session

from app.models import FinancialObligation
from app.models.business import NON_DEFERRABLE_CATEGORIES
from app.services.common import BadRequest, NotFound
from app.services.finance import financing
from app.services.finance.money import interest_half_up, share_floor, share_half_up
from app.services.finance.projection import (
    SIMULATED,
    CashEvent,
    apply_scenario,
    gather,
    run_projection,
)
from app.services.instalments import add_months

MAX_ADJUSTMENTS = 50


def _sim_event(key: str, day: date, amount: int, category: str, label: str,
               invoice_id: UUID | None = None) -> CashEvent:
    return CashEvent(key=f"sim:{key}", date=day, amount_paise=amount, category=category,
                     certainty=SIMULATED, label=label, source_type="simulation",
                     invoice_id=invoice_id)


def _invoice_events(events: list[CashEvent], invoice_id: UUID) -> list[CashEvent]:
    return [e for e in events if e.invoice_id == invoice_id and e.amount_paise > 0]


def _require_invoice(inputs, invoice_id: UUID):
    invoice = inputs.invoices.get(invoice_id)
    if invoice is None:
        raise NotFound(f"Open receivable invoice {invoice_id} not found")
    return invoice


def apply_adjustments(session: Session, organization_id: UUID, inputs,
                      events: list[CashEvent], adjustments: list[dict]
                      ) -> tuple[list[CashEvent], list[dict]]:
    events = list(events)
    applied = []
    start = inputs.start
    for index, adj in enumerate(adjustments):
        kind = adj["type"]
        note: dict = {"index": index, "type": kind}
        if kind == "delayed_customer_payment":
            targets = [e for e in events if e.amount_paise > 0 and e.invoice_id is not None and (
                (adj.get("invoice_id") and e.invoice_id == adj["invoice_id"])
                or (adj.get("customer_id") and inputs.invoices.get(e.invoice_id)
                    and inputs.invoices[e.invoice_id].party_id == adj["customer_id"]))]
            if not targets:
                raise BadRequest(f"Adjustment {index}: no projected collection matches")
            delay = timedelta(days=adj["delay_days"])
            keys = {e.key for e in targets}
            events = [replace(e, date=e.date + delay) if e.key in keys else e for e in events]
            note["affected_paise"] = sum(e.amount_paise for e in targets)
        elif kind == "partial_collection":
            invoice = _require_invoice(inputs, adj["invoice_id"])
            targets = _invoice_events(events, invoice.id)
            keys = {e.key for e in targets}
            events = [e for e in events if e.key not in keys]
            amount = adj.get("amount_paise") or share_floor(invoice.outstanding_paise,
                                                            adj.get("percent_bps") or 0)
            if amount <= 0 or amount > invoice.outstanding_paise:
                raise BadRequest(f"Adjustment {index}: amount must be between 1 paise and the "
                                 "outstanding balance")
            events.append(_sim_event(f"{index}:partial", max(adj["date"], start), amount,
                                     "sim_partial_collection",
                                     f"Partial collection of {invoice.number}", invoice.id))
            remainder_date = adj.get("remainder_date")
            if remainder_date and amount < invoice.outstanding_paise:
                events.append(_sim_event(f"{index}:remainder", max(remainder_date, start),
                                         invoice.outstanding_paise - amount,
                                         "sim_partial_collection",
                                         f"Remainder of {invoice.number}", invoice.id))
            note["collected_paise"] = amount
        elif kind in ("equipment_purchase", "unexpected_expense"):
            events.append(_sim_event(f"{index}:{kind}", max(adj["date"], start),
                                     -adj["amount_paise"], f"sim_{kind}",
                                     adj.get("label") or kind.replace("_", " ").title()))
            note["outflow_paise"] = adj["amount_paise"]
        elif kind == "additional_employee":
            months = adj.get("months") or 12
            first = max(adj["start_date"], start)
            for month in range(months):
                events.append(_sim_event(f"{index}:salary:{month}", add_months(first, month),
                                         -adj["monthly_cost_paise"], "sim_additional_employee",
                                         adj.get("label") or "Additional employee cost"))
            note["monthly_cost_paise"] = adj["monthly_cost_paise"]
        elif kind == "early_payment_discount":
            invoice = _require_invoice(inputs, adj["invoice_id"])
            targets = _invoice_events(events, invoice.id)
            keys = {e.key for e in targets}
            events = [e for e in events if e.key not in keys]
            discount = share_half_up(invoice.outstanding_paise, adj["discount_bps"])
            events.append(_sim_event(f"{index}:discount", max(adj["pay_by"], start),
                                     invoice.outstanding_paise - discount, "sim_early_discount",
                                     f"Discounted early payment of {invoice.number}", invoice.id))
            note["discount_paise"] = discount
        elif kind == "invoice_financing":
            invoice = _require_invoice(inputs, adj["invoice_id"])
            profile = next((p for p in financing.PROFILES
                            if p.code == adj.get("profile_code", "illustrative_b")), None)
            if profile is None:
                raise BadRequest(f"Adjustment {index}: unknown profile_code")
            advance_rate = adj.get("advance_rate_bps") or profile.advance_rate_bps
            annual = adj.get("annual_rate_bps") or profile.annual_rate_bps
            fee_bps = adj.get("processing_fee_bps")
            fee_bps = profile.processing_fee_bps if fee_bps is None else fee_bps
            due = invoice.due_date or start
            tenor = financing.tenor_days(due, start)
            advance = share_floor(invoice.outstanding_paise, advance_rate)
            cost = interest_half_up(advance, annual, tenor) + share_half_up(advance, fee_bps)
            disbursal = max(adj.get("disbursal_date") or financing.disbursal_date(start), start)
            events.append(_sim_event(f"{index}:advance", disbursal, advance - cost,
                                     "sim_invoice_financing",
                                     f"Simulated financing of {invoice.number}", invoice.id))
            targets = _invoice_events(events, invoice.id)
            repay_on = max((e.date for e in targets), default=due)
            events.append(_sim_event(f"{index}:repay", max(repay_on, start), -advance,
                                     "sim_financing_repayment",
                                     f"Advance repaid from {invoice.number} collection",
                                     invoice.id))
            note.update(advance_paise=advance, cost_paise=cost, tenor_days=tenor,
                        simulated=True, disclaimer=financing.DISCLAIMER)
        elif kind == "reschedule_obligation":
            obligation = session.get(FinancialObligation, adj["obligation_id"])
            if obligation is None or obligation.organization_id != organization_id \
                    or obligation.status != "planned":
                raise NotFound(f"Adjustment {index}: planned obligation not found")
            targets = sorted((e for e in events if e.source_type == "obligation"
                              and e.source_id == obligation.id), key=lambda e: e.date)
            occurrence = adj.get("occurrence_date")
            target = next((e for e in targets if occurrence is None
                           or e.nominal_date == occurrence), None)
            if target is None:
                raise BadRequest(f"Adjustment {index}: obligation is not in the horizon")
            permitted = (obligation.is_deferrable
                         and obligation.category not in NON_DEFERRABLE_CATEGORIES
                         and adj["new_date"] <= (target.nominal_date or target.date)
                         + timedelta(days=obligation.max_deferral_days))
            note["permissible"] = permitted
            if not permitted and not adj.get("allow_impermissible", False):
                raise BadRequest(f"Adjustment {index}: rescheduling '{obligation.description}' "
                                 "to that date is not permitted by its recorded terms")
            events = [replace(e, date=max(adj["new_date"], start)) if e.key == target.key else e
                      for e in events]
        else:  # pragma: no cover - schema restricts types
            raise BadRequest(f"Unsupported adjustment type {kind}")
        applied.append(note)
    return events, applied


def simulate(session: Session, organization_id: UUID, *, adjustments: list[dict],
             horizon_days: int = 30, scenario: str = "expected",
             min_balance_paise: int = 0) -> dict:
    if len(adjustments) > MAX_ADJUSTMENTS:
        raise BadRequest(f"At most {MAX_ADJUSTMENTS} adjustments per simulation")
    inputs = gather(session, organization_id, horizon_days)
    base_events = apply_scenario(inputs.events, scenario, inputs.start)
    baseline = run_projection(inputs.opening_paise, base_events, inputs.start, horizon_days,
                              min_balance_paise)
    sim_events, applied = apply_adjustments(session, organization_id, inputs, base_events,
                                            adjustments)
    simulated = run_projection(inputs.opening_paise, sim_events, inputs.start, horizon_days,
                               min_balance_paise)
    difference = [{"date": b["date"], "baseline_closing_paise": b["closing_paise"],
                   "simulated_closing_paise": s["closing_paise"],
                   "difference_paise": s["closing_paise"] - b["closing_paise"]}
                  for b, s in zip(baseline["timeline"], simulated["timeline"], strict=True)]

    def summary(result: dict) -> dict:
        return {k: result[k] for k in ("opening_balance_paise", "closing_balance_paise",
                                       "confirmed_closing_balance_paise", "total_inflow_paise",
                                       "total_outflow_paise", "lowest_balance_paise",
                                       "lowest_balance_date", "earliest_shortage_date",
                                       "max_shortfall_paise")}

    base_s, sim_s = summary(baseline), summary(simulated)
    return {
        "persisted": False, "scenario": scenario, "horizon_days": horizon_days,
        "start_date": inputs.start, "adjustments_applied": applied,
        "baseline": {**base_s, "timeline": baseline["timeline"]},
        "simulated": {**sim_s, "timeline": simulated["timeline"]},
        "difference": {
            "closing_balance_paise": sim_s["closing_balance_paise"]
            - base_s["closing_balance_paise"],
            "lowest_balance_paise": sim_s["lowest_balance_paise"]
            - base_s["lowest_balance_paise"],
            "max_shortfall_paise": sim_s["max_shortfall_paise"] - base_s["max_shortfall_paise"],
            "remaining_funds_paise": sim_s["closing_balance_paise"],
            "timeline": difference,
        },
        "warnings": inputs.warnings,
        "disclaimer": "What-if simulation. Real invoices, obligations and agreements are "
                      "unchanged and nothing is saved. Financing figures are illustrative; "
                      "CashBridge is not a lender.",
    }
