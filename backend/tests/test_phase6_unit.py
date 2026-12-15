"""Pure Phase 6 calculations: no database."""

from datetime import date, timedelta
from uuid import uuid4

from app.services.finance import financing
from app.services.finance.money import interest_half_up, rupees, share_floor, share_half_up
from app.services.finance.projection import (
    COMMITTED,
    EXPECTED,
    OUTFLOW,
    PENDING_SETTLEMENT,
    CashEvent,
    apply_scenario,
    run_projection,
)
from app.services.finance.receivables import OpenInvoice, ageing, ageing_bucket
from app.services.finance.reports import to_csv

START = date(2027, 1, 1)


def event(key, day, amount, category, certainty):
    return CashEvent(key=key, date=day, amount_paise=amount, category=category,
                     certainty=certainty, label=key, source_type="test")


def test_integer_rounding_rules():
    assert share_floor(999, 5_000) == 499          # receipts round down
    assert share_half_up(999, 5_000) == 500        # costs round half up
    assert share_half_up(1, 5_000) == 1
    assert interest_half_up(10_000_000, 1_825, 20) == 100_000  # 1,00,000 x 18.25% x 20/365
    assert rupees(123_456) == "1234.56" and rupees(-5) == "-0.05"


def test_projection_detects_earliest_shortage_and_separates_confirmed_funds():
    events = [event("rent", START + timedelta(days=3), -500_000, "obligation_rent", OUTFLOW),
              event("inv", START + timedelta(days=5), 300_000, "invoice_due", EXPECTED),
              event("pay", START + timedelta(days=2), 100_000, "gateway_settlement",
                    PENDING_SETTLEMENT),
              event("sal", START + timedelta(days=6), -400_000, "obligation_salary", OUTFLOW)]
    result = run_projection(450_000, events, START, 10)
    rows = {r["date"]: r for r in result["timeline"]}
    assert rows[START + timedelta(days=3)]["closing_paise"] == 50_000
    assert rows[START + timedelta(days=6)]["closing_paise"] == -50_000
    assert result["earliest_shortage_date"] == START + timedelta(days=6)
    assert result["shortage_amount_paise"] == 50_000
    assert result["lowest_balance_paise"] == -50_000
    # Confirmed balance excludes the expected invoice collection.
    assert rows[START + timedelta(days=6)]["confirmed_closing_paise"] == -350_000
    assert result["earliest_confirmed_shortage_date"] == START + timedelta(days=6)
    assert result["total_inflow_paise"] == 400_000 and result["total_outflow_paise"] == 900_000


def test_minimum_balance_threshold_and_beyond_horizon():
    events = [event("a", START + timedelta(days=1), -100, "obligation_rent", OUTFLOW),
              event("late", START + timedelta(days=40), 999, "invoice_due", EXPECTED)]
    result = run_projection(1_000, events, START, 7, min_balance_paise=950)
    assert result["earliest_shortage_date"] == START + timedelta(days=1)
    assert result["shortage_amount_paise"] == 50
    assert result["beyond_horizon"]["inflow_paise"] == 999


def test_scenarios_apply_explicit_rules_and_never_touch_outflows():
    events = [event("due", START + timedelta(days=10), 1_001, "invoice_due", EXPECTED),
              event("over", START, 2_001, "invoice_overdue", EXPECTED),
              event("inst", START + timedelta(days=3), 500, "instalment", COMMITTED),
              event("out", START + timedelta(days=4), -700, "obligation_rent", OUTFLOW)]
    conservative = {e.key: e for e in apply_scenario(events, "conservative", START)}
    expected = {e.key: e for e in apply_scenario(events, "expected", START)}
    optimistic = {e.key: e for e in apply_scenario(events, "optimistic", START)}
    assert conservative["due"].amount_paise == 500  # 50%, rounded down
    assert conservative["due"].date == START + timedelta(days=40)
    assert "over" not in conservative  # overdue: 0% in the conservative case
    assert conservative["inst"].date == START + timedelta(days=10)
    assert expected["over"].amount_paise == 1_000 and expected["over"].date == START + \
        timedelta(days=30)
    assert optimistic["due"].date == START + timedelta(days=10)
    for result in (conservative, expected, optimistic):
        assert result["out"].amount_paise == -700 and result["out"].date == START + \
            timedelta(days=4)


def _invoice(due, outstanding=100):
    return OpenInvoice(id=uuid4(), number="X", kind="receivable", party_id=uuid4(),
                       party_name="P", issue_date=None, due_date=due, total_paise=outstanding,
                       adjustments_paise=0, paid_paise=0, outstanding_paise=outstanding,
                       payment_status="unpaid", has_unresolved_dispute=False,
                       active_agreement_id=None, active_agreement_kind=None)


def test_ageing_bucket_boundaries():
    on = START
    cases = {0: "current", -5: "current", 1: "1_30", 30: "1_30", 31: "31_60", 60: "31_60",
             61: "61_90", 90: "61_90", 91: "90_plus"}
    for days_overdue, bucket in cases.items():
        assert ageing_bucket(_invoice(on - timedelta(days=days_overdue)), on) == bucket
    report = ageing([_invoice(on - timedelta(days=45), 300), _invoice(on, 200)], on)
    totals = {b["bucket"]: b["outstanding_paise"] for b in report["buckets"]}
    assert totals == {"current": 200, "1_30": 0, "31_60": 300, "61_90": 0, "90_plus": 0}
    assert report["total_outstanding_paise"] == 500


def test_illustrative_financing_costs_are_exact():
    profile = financing.PROFILES[1]  # 85% advance, 16.50% a year, 0.75% fee
    offer = financing.compute_offer(profile, 10_000_000, 10_000_000, START + timedelta(days=45),
                                    START)
    assert offer["advance_paise"] == 8_500_000
    assert offer["tenor_days"] == 60
    assert offer["interest_paise"] == 230_548   # 85,000 x 16.5% x 60/365 = 2,305.479...
    assert offer["processing_fee_paise"] == 63_750
    assert offer["fee_paise"] == 294_298
    assert offer["net_disbursal_paise"] == 8_205_702
    assert offer["repayment_paise"] == 8_500_000
    assert offer["effective_annual_cost_bps"] == 2_181
    capped = financing.compute_offer(profile, 10_000_000, 1_000_000, START, START)
    assert capped["advance_paise"] == 1_000_000 and capped["tenor_days"] == 15


def test_csv_export_adds_exact_rupee_columns():
    text = to_csv([{"name": "A", "amount_paise": 12_345}, {"name": "B", "amount_paise": None}],
                  ["name", "amount_paise"])
    lines = text.strip().splitlines()
    assert lines[0] == "name,amount_paise,amount_inr"
    assert lines[1] == "A,12345,123.45"
    assert lines[2] == "B,,"
