"""Working Capital Rescue: deterministic recovery options for a projected cash shortage.

Every option is a suggestion. Nothing here sends reminders, creates agreements, approves
discounts, moves obligations or starts financing. Each option is evaluated by re-running the
same projection with the option applied, so its effect on dated balances is exact under the
stated assumptions.
"""

from dataclasses import dataclass, field, replace
from datetime import date, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import FinancialObligation
from app.services.finance import financing
from app.services.finance.money import share_half_up
from app.services.finance.projection import (
    COMMITTED,
    SIMULATED,
    CashEvent,
    apply_scenario,
    gather,
    run_projection,
)

FOLLOW_UP_DAYS = 7
DEFAULT_DISCOUNT_BPS = 200
MAX_DISCOUNT_BPS = 500
EARLY_PAYMENT_DAYS = 7

# Lower runs first when combining; zero-cost actions come before costly ones.
TYPE_ORDER = ("follow_up_commitments", "collect_partial_payments", "prioritize_overdue",
              "reschedule_expense", "early_payment_discount", "simulated_financing")


@dataclass
class Option:
    type: str
    key: str
    title: str
    related: dict
    amount_paise: int
    cost_paise: int
    expected_date: date
    assumptions: list[str]
    risks: list[str]
    remove_keys: set[str] = field(default_factory=set)
    add_events: list[CashEvent] = field(default_factory=list)
    invoice_id: UUID | None = None
    effect: dict | None = None

    def as_dict(self) -> dict:
        return {"id": self.key, "type": self.type, "title": self.title, "related": self.related,
                "amount_paise": self.amount_paise, "cost_paise": self.cost_paise,
                "expected_date": self.expected_date, "assumptions": self.assumptions,
                "risks": self.risks, "effect": self.effect,
                "requires_manual_action": True, "automatically_executed": False}


def _apply(events: list[CashEvent], options: list[Option]) -> list[CashEvent]:
    removed = set().union(*(o.remove_keys for o in options)) if options else set()
    result = [e for e in events if e.key not in removed]
    for option in options:
        result.extend(option.add_events)
    return result


def _summary(result: dict, shortage_date: date | None) -> dict:
    on_date = None
    if shortage_date is not None:
        on_date = next((r["closing_paise"] for r in result["timeline"]
                        if r["date"] == shortage_date), None)
    return {"lowest_balance_paise": result["lowest_balance_paise"],
            "lowest_balance_date": result["lowest_balance_date"],
            "earliest_shortage_date": result["earliest_shortage_date"],
            "max_shortfall_paise": result["max_shortfall_paise"],
            "closing_balance_paise": result["closing_balance_paise"],
            "balance_on_baseline_shortage_date_paise": on_date}


def _effect(baseline: dict, after: dict, shortage_date: date | None) -> dict:
    before_s, after_s = _summary(baseline, shortage_date), _summary(after, shortage_date)
    return {"before": before_s, "after": after_s,
            "shortfall_reduction_paise": before_s["max_shortfall_paise"]
            - after_s["max_shortfall_paise"],
            "lowest_balance_change_paise": after_s["lowest_balance_paise"]
            - before_s["lowest_balance_paise"],
            "resolves_shortage": after["earliest_shortage_date"] is None}


def _invoice_related(invoice) -> dict:
    return {"invoice_id": invoice.id, "invoice_number": invoice.number,
            "customer_id": invoice.party_id, "customer_name": invoice.party_name,
            "outstanding_paise": invoice.outstanding_paise, "due_date": invoice.due_date}


def build_options(session: Session, organization_id: UUID, inputs, scenario_events,
                  window_end: date, discount_bps: int) -> list[Option]:
    """window_end: options must act on or before the date of the lowest projected balance."""
    today = inputs.start
    by_key = {e.key: e for e in scenario_events}
    options: list[Option] = []

    for event in inputs.events:
        invoice = inputs.invoices.get(event.invoice_id) if event.invoice_id else None
        current = by_key.get(event.key)
        current_amount = current.amount_paise if current else 0
        current_date = current.date if current else None
        follow_up = today + timedelta(days=FOLLOW_UP_DAYS)

        if event.category == "invoice_overdue" and invoice is not None:
            gain = event.amount_paise - current_amount
            if gain <= 0 and current_date is not None and current_date <= follow_up:
                continue
            options.append(Option(
                type="prioritize_overdue", key=f"overdue:{invoice.id}",
                title=f"Prioritise collection of overdue invoice {invoice.number}",
                related=_invoice_related(invoice), amount_paise=event.amount_paise,
                cost_paise=0, expected_date=follow_up, invoice_id=invoice.id,
                assumptions=[(f"Focused follow-up collects the full outstanding balance within "
                             f"{FOLLOW_UP_DAYS} days."),
                             f"Invoice is {invoice.days_past_due(today)} days overdue."],
                risks=["The customer may still not pay; collection is not guaranteed.",
                       "Repeated reminders can strain the customer relationship."],
                remove_keys={event.key},
                add_events=[replace(event, date=follow_up, certainty=SIMULATED,
                                    category="rescue_collection")]))
        elif event.category == "missed_instalment" and invoice is not None:
            options.append(Option(
                type="collect_partial_payments", key=f"partial:{event.source_id}",
                title=f"Collect the agreed instalment for {invoice.number}",
                related={**_invoice_related(invoice), "instalment_id": event.source_id,
                         "agreement_id": invoice.active_agreement_id},
                amount_paise=event.amount_paise, cost_paise=0, expected_date=follow_up,
                invoice_id=invoice.id,
                assumptions=["The customer already agreed to this payment.",
                             (f"Follow-up collects the remaining instalment within "
                             f"{FOLLOW_UP_DAYS} days.")],
                risks=["The instalment was missed or is overdue; a further delay is possible."],
                remove_keys={event.key},
                add_events=[replace(event, date=follow_up, certainty=SIMULATED,
                                    category="rescue_collection")]))
        elif (event.category == "instalment" and invoice is not None
              and event.date <= window_end and current is not None
              and (current.date > event.date or current_amount < event.amount_paise)):
            options.append(Option(
                type="follow_up_commitments", key=f"commitment:{event.source_id}",
                title=f"Confirm upcoming customer commitment for {invoice.number}",
                related={**_invoice_related(invoice), "instalment_id": event.source_id,
                         "agreement_id": invoice.active_agreement_id},
                amount_paise=event.amount_paise, cost_paise=0, expected_date=event.date,
                invoice_id=invoice.id,
                assumptions=[("A reminder before the due date secures payment on the agreed "
                             "date instead of the scenario's assumed delay.")],
                risks=["The customer may pay late regardless."],
                remove_keys={event.key},
                add_events=[replace(event, certainty=COMMITTED)]))
        elif (event.category == "invoice_due" and invoice is not None
              and invoice.due_date is not None and invoice.active_agreement_id is None
              and current_date is not None):
            pay_by = today + timedelta(days=EARLY_PAYMENT_DAYS)
            if pay_by >= current_date or pay_by > invoice.due_date:
                continue
            discount = share_half_up(event.amount_paise, discount_bps)
            options.append(Option(
                type="early_payment_discount", key=f"discount:{invoice.id}",
                title=f"Offer {discount_bps / 100:.2f}% early payment discount on "
                      f"{invoice.number}",
                related=_invoice_related(invoice), amount_paise=event.amount_paise - discount,
                cost_paise=discount, expected_date=pay_by, invoice_id=invoice.id,
                assumptions=[(f"Customer accepts a {discount_bps} bps discount and pays by "
                             f"{pay_by.isoformat()}."),
                             ("Discount needs business approval through Smart Negotiation; "
                             "nothing is offered automatically.")],
                risks=["The customer may decline; the discount permanently reduces revenue.",
                       "Customers may come to expect discounts."],
                remove_keys={event.key},
                add_events=[replace(event, date=pay_by, amount_paise=event.amount_paise - discount,
                                    certainty=SIMULATED, category="rescue_discount")]))

    # Permissible expense rescheduling: only obligations explicitly marked deferrable.
    deferrable = {o.id: o for o in session.scalars(select(FinancialObligation).where(
        FinancialObligation.organization_id == organization_id,
        FinancialObligation.status == "planned",
        FinancialObligation.is_deferrable.is_(True),
        FinancialObligation.max_deferral_days > 0))}
    for event in inputs.events:
        obligation = deferrable.get(event.source_id) if event.source_type == "obligation" \
            else None
        if obligation is None or event.date > window_end:
            continue
        new_date = (event.nominal_date or event.date) + timedelta(
            days=obligation.max_deferral_days)
        if new_date <= event.date:
            continue
        options.append(Option(
            type="reschedule_expense", key=f"defer:{event.key}",
            title=f"Request to reschedule '{obligation.description}' to {new_date.isoformat()}",
            related={"obligation_id": obligation.id, "category": obligation.category,
                     "original_due_date": event.nominal_date, "proposed_due_date": new_date,
                     "max_deferral_days": obligation.max_deferral_days},
            amount_paise=-event.amount_paise, cost_paise=0, expected_date=new_date,
            assumptions=[(f"The payee agrees to a deferral of up to "
                         f"{obligation.max_deferral_days} days, as recorded on the obligation.")],
            risks=["The payee may refuse or charge late fees; the amount is still owed.",
                   "Salaries, loan repayments and taxes are never suggested for deferral."],
            remove_keys={event.key}, add_events=[replace(event, date=new_date)]))

    # Simulated invoice financing for eligible invoices with complete documents.
    candidates = financing.candidates(session, organization_id) if inputs.invoices else []
    for row in candidates:
        if not row["documents"]["complete"]:
            continue
        invoice = inputs.invoices.get(row["invoice_id"])
        key = f"invoice:{row['invoice_id']}"
        current = by_key.get(key)
        terms = financing.best_illustrative_terms(invoice, today) if invoice else None
        if terms is None:
            continue
        disbursal = financing.disbursal_date(today)
        collected = current.amount_paise if current else 0
        collected_on = current.date if current else invoice.due_date
        adds = [CashEvent(key=f"financing:{invoice.id}", date=disbursal,
                          amount_paise=terms["net_disbursal_paise"], category="rescue_financing",
                          certainty=SIMULATED, label=f"Simulated financing of {invoice.number}",
                          source_type="simulated_financing", invoice_id=invoice.id)]
        remainder = collected - terms["repayment_paise"]
        if remainder != 0:
            adds.append(CashEvent(key=f"financing-settle:{invoice.id}", date=collected_on,
                                  amount_paise=remainder, category="rescue_financing_settlement",
                                  certainty=SIMULATED,
                                  label=f"Customer payment of {invoice.number} net of advance "
                                        "repayment", source_type="simulated_financing",
                                  invoice_id=invoice.id))
        options.append(Option(
            type="simulated_financing", key=f"financing:{invoice.id}",
            title=f"Explore simulated financing of {invoice.number}",
            related={**_invoice_related(invoice), "profile_code": terms["profile_code"],
                     "advance_paise": terms["advance_paise"],
                     "net_disbursal_paise": terms["net_disbursal_paise"]},
            amount_paise=terms["net_disbursal_paise"], cost_paise=terms["fee_paise"],
            expected_date=disbursal, invoice_id=invoice.id,
            assumptions=[(f"{terms['profile_label']}: advance "
                         f"{terms['advance_rate_bps']} bps of outstanding, "
                         f"{terms['annual_rate_bps']} bps a year for {terms['tenor_days']} "
                         "days, fee and interest deducted upfront."),
                         (f"Funds would arrive {financing.DISBURSAL_DAYS} days from today if an "
                         "authorised financial partner agreed."),
                         "The advance is repaid from the customer's payment."],
            risks=[("SIMULATION ONLY: CashBridge is not a lender; no eligibility or approval "
                   "is implied."),
                   ("If the customer pays less than the advance, the business must repay the "
                   "difference.")],
            remove_keys={key}, add_events=adds))
    return options


def _combine(options: list[Option]) -> list[Option]:
    """One strategy per invoice (the one with the larger shortfall reduction, then the lower
    cost) and per obligation occurrence; the result keeps the given order."""
    best: dict[UUID, Option] = {}
    for option in options:
        if option.invoice_id is None:
            continue
        current = best.get(option.invoice_id)
        rank = (-option.effect["shortfall_reduction_paise"], option.cost_paise,
                TYPE_ORDER.index(option.type))
        if current is None or rank < (-current.effect["shortfall_reduction_paise"],
                                      current.cost_paise, TYPE_ORDER.index(current.type)):
            best[option.invoice_id] = option
    used_keys: set[str] = set()
    chosen = []
    for option in options:
        if option.invoice_id is not None and best[option.invoice_id] is not option:
            continue
        if option.remove_keys & used_keys:
            continue
        chosen.append(option)
        used_keys |= option.remove_keys
    return chosen


def _ordered(options: list[Option]) -> list[Option]:
    return sorted(options, key=lambda o: (TYPE_ORDER.index(o.type), o.expected_date,
                                          -o.amount_paise, o.key))


def rescue_plan(session: Session, organization_id: UUID, *, horizon_days: int = 30,
                scenario: str = "expected", min_balance_paise: int = 0,
                discount_bps: int = DEFAULT_DISCOUNT_BPS) -> dict:
    inputs = gather(session, organization_id, horizon_days)
    events = apply_scenario(inputs.events, scenario, inputs.start)
    baseline = run_projection(inputs.opening_paise, events, inputs.start, horizon_days,
                              min_balance_paise)
    shortage_date = baseline["earliest_shortage_date"]
    response = {
        "scenario": scenario, "horizon_days": horizon_days, "start_date": inputs.start,
        "minimum_balance_paise": min_balance_paise,
        "baseline": _summary(baseline, shortage_date),
        "shortage_detected": shortage_date is not None, "options": [], "combinations": [],
        "warnings": inputs.warnings,
        "disclaimer": "Suggestions only. CashBridge never sends reminders, offers discounts, "
                      "changes agreements, reschedules expenses or arranges financing "
                      "automatically. Financing options are simulations; CashBridge is not a "
                      "lender.",
    }
    if shortage_date is None:
        return response
    window_end = max(shortage_date, baseline["lowest_balance_date"])
    options = build_options(session, organization_id, inputs, events, window_end, discount_bps)
    for option in options:
        result = run_projection(inputs.opening_paise, _apply(events, [option]), inputs.start,
                                horizon_days, min_balance_paise)
        option.effect = _effect(baseline, result, shortage_date)
    useful = [o for o in options if o.effect["lowest_balance_change_paise"] > 0
              or o.effect["shortfall_reduction_paise"] > 0]
    useful = _ordered(useful)
    response["options"] = [o.as_dict() for o in sorted(
        useful, key=lambda o: (-o.effect["shortfall_reduction_paise"], o.cost_paise, o.key))]

    groups = {
        "collections_only": ("follow_up_commitments", "collect_partial_payments",
                             "prioritize_overdue"),
        "collections_and_rescheduling": ("follow_up_commitments", "collect_partial_payments",
                                         "prioritize_overdue", "reschedule_expense"),
        "collections_and_discounts": ("follow_up_commitments", "collect_partial_payments",
                                      "prioritize_overdue", "early_payment_discount"),
        "all_including_simulated_financing": TYPE_ORDER,
    }
    combos = []
    for name, types in groups.items():
        picked = _combine([o for o in useful if o.type in types])
        if picked:
            combos.append(_combo(name, picked, inputs, events, baseline, shortage_date,
                                 horizon_days, min_balance_paise))
    # Smallest-cost set that closes the gap: add options in cost order until resolved.
    minimal: list[Option] = []
    for option in sorted(useful, key=lambda o: (o.cost_paise, TYPE_ORDER.index(o.type),
                                                -o.effect["shortfall_reduction_paise"], o.key)):
        trial = _combine(minimal + [option])
        if len(trial) == len(minimal):
            continue
        minimal = trial
        result = run_projection(inputs.opening_paise, _apply(events, minimal), inputs.start,
                                horizon_days, min_balance_paise)
        if result["earliest_shortage_date"] is None:
            break
    if minimal:
        combos.append(_combo("lowest_cost_to_close_gap", minimal, inputs, events, baseline,
                             shortage_date, horizon_days, min_balance_paise))
    response["combinations"] = combos
    return response


def _combo(name, picked, inputs, events, baseline, shortage_date, horizon_days, minimum):
    result = run_projection(inputs.opening_paise, _apply(events, picked), inputs.start,
                            horizon_days, minimum)
    return {"name": name, "option_ids": [o.key for o in picked],
            "total_amount_paise": sum(o.amount_paise for o in picked),
            "total_cost_paise": sum(o.cost_paise for o in picked),
            "includes_simulated_financing": any(o.type == "simulated_financing"
                                                for o in picked),
            "effect": _effect(baseline, result, shortage_date),
            "timeline": [{"date": r["date"], "closing_paise": r["closing_paise"]}
                         for r in result["timeline"]]}

