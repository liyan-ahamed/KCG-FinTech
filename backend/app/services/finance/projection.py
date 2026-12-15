"""Deterministic cash flow projection.

1. `collect_events` reads real records into nominal events (full amount, contractual date).
   Each receivable appears once: through its open instalments when an agreement is active,
   otherwise through the invoice itself. A payable invoice linked to an obligation appears
   only through that obligation.
2. `apply_scenario` turns nominal inflows into scenario inflows using the explicit rules in
   SCENARIO_RULES. Outflows are never reduced by a scenario.
3. `run_projection` produces a dated daily timeline from verified starting cash.

Projected collections are expectations, never confirmed funds: every timeline row separates
confirmed cash from pending settlements, committed instalments and expected collections.
"""

from collections import defaultdict
from dataclasses import dataclass, replace
from datetime import UTC, date, datetime, time, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import FinancialObligation, InstalmentSchedule, PaymentAgreement
from app.services.common import business_today
from app.services.finance import positions
from app.services.finance.money import share_floor
from app.services.finance.receivables import OpenInvoice, open_invoices
from app.services.instalments import add_months

SCENARIOS = ("conservative", "expected", "optimistic")
HORIZONS = (7, 15, 30, 60, 90)
MAX_HORIZON_DAYS = 180
SETTLEMENT_DAYS = 2  # Razorpay standard settlement assumption: capture date + 2 days

# Inflow certainty, from most to least certain.
PENDING_SETTLEMENT = "pending_settlement"  # captured gateway funds awaiting settlement
COMMITTED = "committed"                    # instalments of an accepted agreement
EXPECTED = "expected"                      # invoices without an agreement
SIMULATED = "simulated"                    # anything a rescue option or simulation adds
OUTFLOW = "scheduled_outflow"

# category -> scenario -> (collection rate in basis points, delay in days, anchor).
# anchor 'nominal' delays from the contractual date; 'today' from the projection start.
SCENARIO_RULES: dict[str, dict[str, tuple[int, int, str]]] = {
    "gateway_settlement": {"conservative": (10_000, 2, "nominal"),
                           "expected": (10_000, 0, "nominal"),
                           "optimistic": (10_000, 0, "nominal")},
    "instalment": {"conservative": (10_000, 7, "nominal"), "expected": (10_000, 0, "nominal"),
                   "optimistic": (10_000, 0, "nominal")},
    "missed_instalment": {"conservative": (0, 0, "today"), "expected": (5_000, 14, "today"),
                          "optimistic": (10_000, 7, "today")},
    "invoice_due": {"conservative": (5_000, 30, "nominal"), "expected": (10_000, 7, "nominal"),
                    "optimistic": (10_000, 0, "nominal")},
    "invoice_overdue": {"conservative": (0, 0, "today"), "expected": (5_000, 30, "today"),
                        "optimistic": (10_000, 14, "today")},
    "invoice_disputed": {"conservative": (0, 0, "today"), "expected": (0, 0, "today"),
                         "optimistic": (5_000, 30, "today")},
}
CATEGORY_LABELS = {
    "gateway_settlement": "Captured Razorpay payments awaiting settlement",
    "instalment": "Instalments and commitments under accepted agreements",
    "missed_instalment": "Missed or overdue agreed instalments",
    "invoice_due": "Invoices not yet due, without an agreement",
    "invoice_overdue": "Overdue invoices without an agreement",
    "invoice_disputed": "Invoices with an unresolved dispute",
}
UNDATED_INVOICE_DAYS = 30


@dataclass(frozen=True)
class CashEvent:
    key: str
    date: date
    amount_paise: int  # positive inflow, negative outflow
    category: str
    certainty: str
    label: str
    source_type: str
    source_id: UUID | None = None
    invoice_id: UUID | None = None
    counterparty: str | None = None
    nominal_date: date | None = None
    nominal_amount_paise: int | None = None

    def as_dict(self) -> dict:
        return {"key": self.key, "date": self.date, "amount_paise": self.amount_paise,
                "category": self.category, "certainty": self.certainty, "label": self.label,
                "source_type": self.source_type, "source_id": self.source_id,
                "invoice_id": self.invoice_id, "counterparty": self.counterparty,
                "nominal_date": self.nominal_date,
                "nominal_amount_paise": self.nominal_amount_paise}


@dataclass
class ProjectionInputs:
    start: date
    opening_paise: int
    events: list[CashEvent]
    starting: dict
    invoices: dict[UUID, OpenInvoice]
    warnings: list[str]


def scenario_assumptions() -> list[dict]:
    rows = []
    for category, rules in SCENARIO_RULES.items():
        for scenario, (rate, delay, anchor) in rules.items():
            rows.append({"category": category, "label": CATEGORY_LABELS[category],
                         "scenario": scenario, "collection_rate_bps": rate, "delay_days": delay,
                         "anchor": anchor})
    return rows


def general_assumptions() -> list[str]:
    return [
        ("Starting cash is the latest verified bank balance plus the latest cash count, with "
        "recorded movements since; it is never estimated."),
        ("Collections are projected per scenario rule; they are expectations, not guaranteed "
        "funds."),
        f"Captured Razorpay funds are assumed to settle {SETTLEMENT_DAYS} days after capture.",
        ("Each receivable is projected once: through its open instalments when an agreement is "
        "active, otherwise through the invoice due date."),
        ("Planned obligations and payable invoices are paid in full on their due date; overdue "
        "ones are assumed payable today. Scenarios never reduce outflows."),
        "A payable invoice linked to an obligation is projected only through that obligation.",
        "Amounts expected to be received are rounded down to the paise.",
    ]


def _occurrences(obligation: FinancialObligation, start: date, end: date) -> list[date]:
    if obligation.recurrence == "none":
        return [obligation.due_date]
    limit = min(end, obligation.recurrence_end_date or end)
    dates, index = [], 0
    while True:
        if obligation.recurrence == "weekly":
            current = obligation.due_date + timedelta(days=7 * index)
        else:
            current = add_months(obligation.due_date, index)
        if current > limit:
            break
        dates.append(current)
        index += 1
        if index > 400:
            break
    return dates


def collect_events(session: Session, organization_id: UUID, start: date, end: date
                   ) -> tuple[list[CashEvent], dict[UUID, OpenInvoice], list[str]]:
    events: list[CashEvent] = []
    warnings: list[str] = []
    receivables = open_invoices(session, organization_id, "receivable")
    by_id = {invoice.id: invoice for invoice in receivables}

    # Instalments of accepted agreements replace their invoice's own due-date inflow.
    rows = session.execute(
        select(InstalmentSchedule, PaymentAgreement.kind)
        .join(PaymentAgreement,
              (PaymentAgreement.organization_id == InstalmentSchedule.organization_id)
              & (PaymentAgreement.id == InstalmentSchedule.agreement_id))
        .where(InstalmentSchedule.organization_id == organization_id,
               PaymentAgreement.status == "accepted",
               InstalmentSchedule.status.in_(("pending", "partially_paid", "missed")))
        .order_by(InstalmentSchedule.due_date, InstalmentSchedule.sequence))
    scheduled_invoices: set[UUID] = set()
    for instalment, kind in rows:
        invoice = by_id.get(instalment.invoice_id)
        if invoice is None:
            continue  # settled or no longer issued: nothing left to collect
        scheduled_invoices.add(instalment.invoice_id)
        remaining = instalment.amount_paise - instalment.paid_paise
        if remaining <= 0:
            continue
        missed = instalment.status == "missed" or instalment.due_date < start
        events.append(CashEvent(
            key=f"instalment:{instalment.id}", date=max(instalment.due_date, start),
            amount_paise=remaining,
            category="missed_instalment" if missed else "instalment", certainty=COMMITTED,
            label=f"{invoice.number} {kind.replace('_', ' ')} #{instalment.sequence}",
            source_type="instalment", source_id=instalment.id, invoice_id=invoice.id,
            counterparty=invoice.party_name, nominal_date=instalment.due_date,
            nominal_amount_paise=remaining))

    for invoice in receivables:
        if invoice.id in scheduled_invoices or invoice.active_agreement_id is not None:
            continue
        if invoice.has_unresolved_dispute:
            category = "invoice_disputed"
        elif invoice.due_date is None:
            category = "invoice_due"
        elif invoice.due_date < start:
            category = "invoice_overdue"
        else:
            category = "invoice_due"
        due = invoice.due_date or start + timedelta(days=UNDATED_INVOICE_DAYS)
        if invoice.due_date is None:
            warnings.append(f"Invoice {invoice.number} has no due date; assumed due in "
                            f"{UNDATED_INVOICE_DAYS} days.")
        events.append(CashEvent(
            key=f"invoice:{invoice.id}", date=max(due, start),
            amount_paise=invoice.outstanding_paise, category=category, certainty=EXPECTED,
            label=f"Invoice {invoice.number}", source_type="invoice", source_id=invoice.id,
            invoice_id=invoice.id, counterparty=invoice.party_name, nominal_date=due,
            nominal_amount_paise=invoice.outstanding_paise))

    for payment in positions.unsettled_gateway_payments(session, organization_id):
        captured = (payment.captured_at or payment.created_at).date()
        expected = max(captured + timedelta(days=SETTLEMENT_DAYS), start)
        amount = payment.amount_paise - payment.refunded_paise
        events.append(CashEvent(
            key=f"settlement:{payment.id}", date=expected, amount_paise=amount,
            category="gateway_settlement", certainty=PENDING_SETTLEMENT,
            label="Razorpay settlement", source_type="payment", source_id=payment.id,
            nominal_date=expected, nominal_amount_paise=amount))

    # Outflows: planned obligations (recurring ones expanded), then unlinked payables.
    payables = {invoice.id: invoice for invoice in open_invoices(session, organization_id,
                                                                  "payable")}
    obligations = session.scalars(select(FinancialObligation).where(
        FinancialObligation.organization_id == organization_id,
        FinancialObligation.status == "planned").order_by(FinancialObligation.due_date))
    linked: set[UUID] = set()
    for obligation in obligations:
        amount = obligation.amount_paise
        if obligation.invoice_id is not None:
            linked.add(obligation.invoice_id)
            payable = payables.get(obligation.invoice_id)
            if payable is None:
                warnings.append(f"Obligation '{obligation.description}' is linked to a payable "
                                "invoice that is already settled; it is excluded.")
                continue
            amount = min(amount, payable.outstanding_paise)
        for occurrence in _occurrences(obligation, start, end):
            events.append(CashEvent(
                key=f"obligation:{obligation.id}:{occurrence.isoformat()}",
                date=max(occurrence, start), amount_paise=-amount,
                category=f"obligation_{obligation.category}", certainty=OUTFLOW,
                label=obligation.description, source_type="obligation",
                source_id=obligation.id, invoice_id=obligation.invoice_id,
                nominal_date=occurrence, nominal_amount_paise=-amount))
    for payable in payables.values():
        if payable.id in linked:
            continue
        due = payable.due_date or start
        events.append(CashEvent(
            key=f"payable:{payable.id}", date=max(due, start),
            amount_paise=-payable.outstanding_paise, category="payable_invoice",
            certainty=OUTFLOW, label=f"Supplier invoice {payable.number}",
            source_type="invoice", source_id=payable.id, invoice_id=payable.id,
            counterparty=payable.party_name, nominal_date=due,
            nominal_amount_paise=-payable.outstanding_paise))
    return events, by_id, warnings


def gather(session: Session, organization_id: UUID, horizon_days: int,
           start: date | None = None) -> ProjectionInputs:
    start = start or business_today()
    end = start + timedelta(days=horizon_days)
    starting = positions.starting_cash(session, organization_id,
                                       datetime.combine(start, time.max, tzinfo=UTC)
                                       if start != business_today() else datetime.now(UTC))
    events, invoices, warnings = collect_events(session, organization_id, start, end)
    if not starting["verified"]:
        warnings.append("No verified bank balance or cash count is recorded; the projection "
                        "starts from zero cash.")
    return ProjectionInputs(start=start, opening_paise=starting["confirmed_paise"],
                            events=events, starting=starting, invoices=invoices,
                            warnings=warnings)


def apply_scenario(events: list[CashEvent], scenario: str, start: date) -> list[CashEvent]:
    if scenario not in SCENARIOS:
        raise ValueError(f"Unknown scenario {scenario}")
    result = []
    for event in events:
        rules = SCENARIO_RULES.get(event.category)
        if event.amount_paise <= 0 or rules is None:
            result.append(event)
            continue
        rate, delay, anchor = rules[scenario]
        amount = share_floor(event.amount_paise, rate)
        if amount <= 0:
            continue
        base = event.date if anchor == "nominal" else start
        result.append(replace(event, amount_paise=amount,
                              date=max(base + timedelta(days=delay), start)))
    return result


def run_projection(opening_paise: int, events: list[CashEvent], start: date,
                   horizon_days: int, min_balance_paise: int = 0) -> dict:
    """Daily timeline. `confirmed_closing` uses confirmed cash and outflows only."""
    end = start + timedelta(days=horizon_days)
    by_day: dict[date, list[CashEvent]] = defaultdict(list)
    beyond = {"inflow_paise": 0, "outflow_paise": 0}
    for event in events:
        if event.date > end:
            beyond["inflow_paise" if event.amount_paise > 0 else "outflow_paise"] += \
                abs(event.amount_paise)
            continue
        by_day[max(event.date, start)].append(event)
    timeline = []
    balance = confirmed = opening_paise
    totals = defaultdict(int)
    shortage = confirmed_shortage = None
    lowest = (opening_paise, start)
    for offset in range(horizon_days + 1):
        day = start + timedelta(days=offset)
        row = {"date": day, "opening_paise": balance, "settlements_in_paise": 0,
               "committed_in_paise": 0, "expected_in_paise": 0, "simulated_in_paise": 0,
               "outflow_paise": 0}
        for event in by_day.get(day, ()):
            if event.amount_paise < 0:
                row["outflow_paise"] += -event.amount_paise
            elif event.certainty == PENDING_SETTLEMENT:
                row["settlements_in_paise"] += event.amount_paise
            elif event.certainty == COMMITTED:
                row["committed_in_paise"] += event.amount_paise
            elif event.certainty == SIMULATED:
                row["simulated_in_paise"] += event.amount_paise
            else:
                row["expected_in_paise"] += event.amount_paise
            totals[event.category] += event.amount_paise
        inflow = (row["settlements_in_paise"] + row["committed_in_paise"]
                  + row["expected_in_paise"] + row["simulated_in_paise"])
        balance += inflow - row["outflow_paise"]
        confirmed += row["settlements_in_paise"] - row["outflow_paise"]
        row.update(inflow_paise=inflow, net_paise=inflow - row["outflow_paise"],
                   closing_paise=balance, confirmed_closing_paise=confirmed,
                   below_minimum=balance < min_balance_paise)
        timeline.append(row)
        if balance < lowest[0]:
            lowest = (balance, day)
        if shortage is None and balance < min_balance_paise:
            shortage = day
        if confirmed_shortage is None and confirmed < min_balance_paise:
            confirmed_shortage = day
    inflows = sum(r["inflow_paise"] for r in timeline)
    outflows = sum(r["outflow_paise"] for r in timeline)
    shortage_row = next((r for r in timeline if r["date"] == shortage), None)
    return {
        "start_date": start, "end_date": end, "horizon_days": horizon_days,
        "opening_balance_paise": opening_paise, "minimum_balance_paise": min_balance_paise,
        "closing_balance_paise": balance, "confirmed_closing_balance_paise": confirmed,
        "total_inflow_paise": inflows, "total_outflow_paise": outflows,
        "lowest_balance_paise": lowest[0], "lowest_balance_date": lowest[1],
        "earliest_shortage_date": shortage,
        "shortage_amount_paise": (min_balance_paise - shortage_row["closing_paise"])
        if shortage_row else 0,
        "max_shortfall_paise": max(min_balance_paise - lowest[0], 0),
        "earliest_confirmed_shortage_date": confirmed_shortage,
        "totals_by_category": dict(sorted(totals.items())),
        "beyond_horizon": beyond, "timeline": timeline,
    }


def project(session: Session, organization_id: UUID, *, horizon_days: int = 30,
            scenarios: tuple[str, ...] = SCENARIOS, min_balance_paise: int = 0,
            include_events: bool = False, start: date | None = None) -> dict:
    inputs = gather(session, organization_id, horizon_days, start)
    results = {}
    for scenario in scenarios:
        events = apply_scenario(inputs.events, scenario, inputs.start)
        result = run_projection(inputs.opening_paise, events, inputs.start, horizon_days,
                                min_balance_paise)
        if include_events:
            result["events"] = [e.as_dict() for e in sorted(events, key=_event_order)]
        results[scenario] = result
    return {
        "generated_at": datetime.now(UTC), "start_date": inputs.start,
        "horizon_days": horizon_days,
        "starting_cash": {"bank": inputs.starting["bank"].as_dict(),
                          "physical_cash": inputs.starting["physical_cash"].as_dict(),
                          "confirmed_paise": inputs.opening_paise,
                          "verified": inputs.starting["verified"]},
        "scenarios": results,
        "assumptions": {"general": general_assumptions(), "rules": scenario_assumptions()},
        "warnings": inputs.warnings,
        "disclaimer": "Projected collections are estimates based on explicit rules and are not "
                      "guaranteed funds.",
    }


def _event_order(event: CashEvent) -> tuple:
    return (event.date, -event.amount_paise, event.key)
