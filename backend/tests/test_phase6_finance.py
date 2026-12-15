"""Phase 6 positions, dashboard, obligations, projections and reports over PostgreSQL."""

from datetime import UTC, datetime, timedelta

import pytest

from app.models import Invoice, Payment
from app.services.finance import positions, projection
from tests import phase6_support as s

pytestmark = pytest.mark.usefixtures("settings_env")


def base(world, path):
    return f"/api/v1/organizations/{world.org_id}/finance{path}"


def void_world_invoices(session, world):
    """The shared fixture issues two small invoices; most tests want a clean slate."""
    for invoice_id in (world.invoice_id, world.second_invoice_id):
        session.get(Invoice, invoice_id).status = "void"
    session.flush()


def test_bank_cash_uses_snapshot_and_later_statement_lines_only(session, world):
    today = s.TODAY()
    org, user = world.org_id, world.users["owner"]
    s.bank_balance(session, org, 1_000_000, s.at(today - timedelta(days=5)))
    s.bank_txn(session, org, user, 999_999, s.at(today - timedelta(days=6)))  # before snapshot
    s.bank_txn(session, org, user, 250_000, s.at(today - timedelta(days=2)))
    s.bank_txn(session, org, user, -50_000, s.at(today - timedelta(days=1)), status="ignored")
    cust = s.customer(session, org)
    inv = s.invoice(session, org, cust, 400_000, today)
    # A bank-method payment is visible on the statement; it must not be added again.
    s.pay(session, org, inv, 250_000, method="bank")
    # Captured gateway funds are not bank cash; settled ones are already in the statement.
    s.gateway_payment(session, org, cust, 70_000, s.at(today - timedelta(days=1)))
    s.gateway_payment(session, org, cust, 30_000, s.at(today - timedelta(days=4)),
                      settlement="settled")
    now = datetime.now(UTC)
    bank = positions.bank_cash(session, org, now)
    assert bank.available and bank.amount_paise == 1_000_000 + 250_000 - 50_000
    assert bank.sources == ["bank_transactions", "cash_balance_snapshots"]
    # Information is current to the latest statement line after the snapshot.
    assert bank.as_of == s.at(today - timedelta(days=1))
    assert bank.accounts[0]["snapshot_as_of"] == s.at(today - timedelta(days=5))
    gateway = positions.unsettled_gateway(session, org)
    assert gateway.amount_paise == 70_000


def test_gateway_payment_matched_by_reconciliation_is_not_pending(session, world):
    from app.models import ReconciliationDecision
    today = s.TODAY()
    cust = s.customer(session, world.org_id)
    payment = s.gateway_payment(session, world.org_id, cust, 40_000, s.at(today))
    txn = s.bank_txn(session, world.org_id, world.users["owner"], 40_000, s.at(today),
                     status="confirmed")
    session.add(ReconciliationDecision(organization_id=world.org_id, transaction_id=txn.id,
                                       payment_id=payment.id, actor_id=world.users["owner"],
                                       action="confirmed"))
    session.flush()
    assert positions.unsettled_gateway(session, world.org_id).amount_paise == 0


def test_physical_cash_deduplicates_ledgered_cash_payments(session, world):
    from app.models import CashLedgerEntry
    today = s.TODAY()
    org = world.org_id
    s.cash_count(session, org, 50_000, s.at(today - timedelta(days=3)))
    cust = s.customer(session, org)
    inv = s.invoice(session, org, cust, 90_000, today)
    ledgered = s.pay(session, org, inv, 20_000, method="cash")
    s.ledger(session, org, 20_000, source_type="cash_payment", source_id=ledgered.id)
    s.pay(session, org, inv, 5_000, method="cash")       # no ledger entry: counted once
    s.ledger(session, org, -10_000, source_type="cash_deposit")
    session.flush()
    for entry in session.query(CashLedgerEntry).filter_by(organization_id=org):
        entry.created_at = datetime.now(UTC)
    cash = positions.physical_cash(session, org, datetime.now(UTC) + timedelta(seconds=1))
    assert cash.amount_paise == 50_000 + 20_000 + 5_000 - 10_000
    from app.models import CashDeposit
    session.add(CashDeposit(organization_id=org, amount_paise=10_000, deposited_on=today,
                            deposited_by=world.users["owner"], reference="DEP-1"))
    session.flush()
    transit = positions.deposits_in_transit(session, org)
    assert transit.amount_paise == 10_000 and transit.accounts[0]["reference"] == "DEP-1"


def test_no_verified_balance_is_reported_not_invented(session, world):
    bank = positions.bank_cash(session, world.org_id, datetime.now(UTC))
    assert not bank.available and bank.amount_paise == 0 and bank.as_of is None
    assert "No verified bank balance" in bank.notes[0]


def test_dashboard_aggregates_real_records(client, session, world):
    today = s.TODAY()
    org, user = world.org_id, world.users["owner"]
    void_world_invoices(session, world)
    s.bank_balance(session, org, 2_000_000, s.at(today - timedelta(days=1)))
    s.cash_count(session, org, 30_000, s.at(today - timedelta(days=1)))
    a = s.customer(session, org, "Anand Stores")
    s.invoice(session, org, a, 500_000, today - timedelta(days=40), number="OD-1")
    partial = s.invoice(session, org, a, 300_000, today + timedelta(days=5), number="PP-1")
    s.pay(session, org, partial, 100_000)
    disputed = s.invoice(session, org, a, 200_000, today + timedelta(days=9), number="DS-1")
    s.dispute(session, org, disputed, amount=50_000)
    scheduled = s.invoice(session, org, a, 400_000, today - timedelta(days=20), number="AG-1")
    s.agreement(session, org, scheduled, [(today - timedelta(days=3), 200_000, 0, "missed"),
                                          (today + timedelta(days=12), 200_000, 0, "pending")])
    sup = s.supplier(session, org, "Steel Co")
    s.invoice(session, org, sup, 150_000, today + timedelta(days=4), kind="payable",
              number="SUP-1")
    s.obligation(session, org, 600_000, today + timedelta(days=2), category="salary")
    s.bank_txn(session, org, user, 12_345, s.at(today))
    session.commit()

    response = client.get(base(world, "/dashboard"), headers=world.auth("staff"))
    assert response.status_code == 200, response.text
    body = response.json()
    cash = body["cash"]
    assert cash["bank"]["amount_paise"] == 2_000_000 + 12_345
    assert cash["bank"]["available"] and cash["bank"]["as_of"]
    assert cash["physical_cash"]["amount_paise"] == 30_000
    assert cash["confirmed_cash_paise"] == 2_042_345
    rec = body["receivables"]
    assert rec["outstanding_paise"] == 500_000 + 200_000 + 200_000 + 400_000
    assert rec["overdue_count"] == 2 and rec["overdue_paise"] == 900_000
    assert rec["partially_paid_count"] == 1 and rec["partially_paid_paise"] == 200_000
    assert body["payables"]["outstanding_paise"] == 150_000
    assert {i["invoice_number"] for i in body["overdue_invoices"]} == {"OD-1", "AG-1"}
    assert body["missed_instalments"]["count"] == 1
    assert body["missed_instalments"]["total_remaining_paise"] == 200_000
    assert body["upcoming_customer_commitments"]["total_remaining_paise"] == 200_000
    assert body["unresolved_disputes"]["count"] == 1
    assert body["unresolved_disputes"]["disputed_amount_paise"] == 50_000
    assert body["unmatched_bank_transactions"]["count"] == 1
    assert body["upcoming_obligations"]["total_paise"] == 750_000
    assert body["recent_verified_payments"][0]["amount_paise"] == 100_000
    assert {t["type"] for t in body["action_items"]} >= {"follow_up_overdue",
                                                        "missed_instalment", "resolve_dispute",
                                                        "reconcile_bank"}
    assert body["charts"]["cash_projection_expected"][0]["closing_paise"] is not None


def test_dashboard_is_tenant_scoped(client, session, world):
    s.bank_balance(session, world.org_id, 5_000_000, s.at(s.TODAY()))
    session.commit()
    assert client.get(base(world, "/dashboard"), headers=world.foreign_auth()).status_code == 404
    foreign = client.get(f"/api/v1/organizations/{world.other_org_id}/finance/dashboard",
                         headers=world.foreign_auth()).json()
    assert foreign["cash"]["bank"]["amount_paise"] == 0
    assert foreign["receivables"]["outstanding_paise"] == 0
    assert client.get(base(world, "/dashboard")).status_code == 401


def test_cash_balance_recording_requires_finance_role(client, world):
    body = {"kind": "bank", "account_label": "HDFC current", "balance_paise": 123_456,
            "as_of": datetime.now(UTC).isoformat(), "source": "manual_entry"}
    assert client.post(base(world, "/cash-balances"), json=body,
                       headers=world.auth("staff")).status_code == 403
    created = client.post(base(world, "/cash-balances"), json=body, headers=world.auth("admin"))
    assert created.status_code == 201, created.text
    assert client.post(base(world, "/cash-balances"), json=body,
                       headers=world.auth("admin")).status_code == 409
    bad = {**body, "kind": "physical_cash", "source": "bank_statement"}
    assert client.post(base(world, "/cash-balances"), json=bad,
                       headers=world.auth("admin")).status_code == 422
    position = client.get(base(world, "/cash-position"), headers=world.auth("staff")).json()
    assert position["bank"]["amount_paise"] == 123_456


def test_obligation_lifecycle_and_rules(client, session, world):
    today = s.TODAY()
    sup = s.supplier(session, world.org_id)
    payable = s.invoice(session, world.org_id, sup, 80_000, today + timedelta(days=6),
                        kind="payable")
    session.commit()
    owner = world.auth("owner")
    salary = {"description": "December salaries", "due_date": str(today + timedelta(days=3)),
              "amount_paise": 900_000, "category": "salary", "is_deferrable": True,
              "max_deferral_days": 5}
    assert client.post(base(world, "/obligations"), json=salary,
                       headers=owner).status_code == 400  # salaries are never deferrable
    salary.update(is_deferrable=False, max_deferral_days=0, recurrence="monthly")
    created = client.post(base(world, "/obligations"), json=salary, headers=owner)
    assert created.status_code == 201, created.text
    obligation_id = created.json()["obligation"]["id"]
    paid = client.post(base(world, f"/obligations/{obligation_id}/mark-paid"), headers=owner)
    assert paid.json()["status"] == "planned"  # recurring: advances to next month
    assert paid.json()["due_date"] > salary["due_date"]

    lookalike = {"description": "Steel", "due_date": str(today + timedelta(days=6)),
                 "amount_paise": 80_000, "category": "supplier", "supplier_id": str(sup.id)}
    assert client.post(base(world, "/obligations"), json=lookalike,
                       headers=owner).status_code == 409
    linked = client.post(base(world, "/obligations"),
                         json={**lookalike, "invoice_id": str(payable.id),
                               "due_date": str(today + timedelta(days=8))}, headers=owner)
    assert linked.status_code == 201, linked.text
    assert client.post(base(world, "/obligations"),
                       json={**lookalike, "invoice_id": str(payable.id)},
                       headers=owner).status_code == 409  # one live obligation per invoice
    # Projected once, on the obligation's date, never also as the supplier invoice.
    events, _, _ = projection.collect_events(session, world.org_id, today,
                                             today + timedelta(days=30))
    outflows = [e for e in events if e.invoice_id == payable.id]
    assert len(outflows) == 1 and outflows[0].date == today + timedelta(days=8)
    assert outflows[0].amount_paise == -80_000

    ref = {"description": "Office rent", "due_date": str(today + timedelta(days=1)),
           "amount_paise": 50_000, "category": "rent", "reference": "RENT-2027-01"}
    first = client.post(base(world, "/obligations"), json=ref, headers=owner).json()
    again = client.post(base(world, "/obligations"), json=ref, headers=owner).json()
    assert first["obligation"]["id"] == again["obligation"]["id"] and again["warnings"]
    listing = client.get(base(world, "/obligations?category=rent"),
                         headers=world.auth("staff")).json()
    assert [o["reference"] for o in listing["items"]] == ["RENT-2027-01"]
    assert client.post(base(world, "/obligations"), json=ref,
                       headers=world.auth("staff")).status_code == 403
    cancelled = client.post(base(world, f"/obligations/{first['obligation']['id']}/cancel"),
                            json={"reason": "Moved office"}, headers=owner)
    assert cancelled.json()["status"] == "cancelled"


def test_projection_counts_each_receivable_once(session, world):
    today = s.TODAY()
    void_world_invoices(session, world)
    cust = s.customer(session, world.org_id)
    plain = s.invoice(session, world.org_id, cust, 100_000, today + timedelta(days=5))
    scheduled = s.invoice(session, world.org_id, cust, 300_000, today + timedelta(days=2))
    s.pay(session, world.org_id, scheduled, 50_000)
    s.agreement(session, world.org_id, scheduled,
                [(today + timedelta(days=4), 125_000, 50_000, "partially_paid"),
                 (today + timedelta(days=18), 125_000, 0, "pending")])
    s.gateway_payment(session, world.org_id, cust, 9_999, s.at(today - timedelta(days=1)))
    events, _, _ = projection.collect_events(session, world.org_id, today,
                                             today + timedelta(days=30))
    by_invoice = {}
    for e in events:
        if e.invoice_id:
            by_invoice.setdefault(e.invoice_id, []).append(e)
    assert [e.amount_paise for e in by_invoice[plain.id]] == [100_000]
    assert sorted(e.amount_paise for e in by_invoice[scheduled.id]) == [75_000, 125_000]
    assert all(e.category == "instalment" for e in by_invoice[scheduled.id])
    settlement = [e for e in events if e.category == "gateway_settlement"]
    assert settlement[0].date == today + timedelta(days=1)


def test_cash_flow_api_returns_three_scenarios(client, session, world):
    today = s.TODAY()
    void_world_invoices(session, world)
    s.bank_balance(session, world.org_id, 100_000, s.at(today))
    cust = s.customer(session, world.org_id)
    s.invoice(session, world.org_id, cust, 200_000, today + timedelta(days=3))
    s.obligation(session, world.org_id, 250_000, today + timedelta(days=5))
    session.commit()
    body = client.get(base(world, "/cash-flow?horizon_days=15&include_events=true"),
                      headers=world.auth("staff")).json()
    assert set(body["scenarios"]) == {"conservative", "expected", "optimistic"}
    assert body["starting_cash"]["confirmed_paise"] == 100_000
    conservative = body["scenarios"]["conservative"]
    optimistic = body["scenarios"]["optimistic"]
    assert conservative["earliest_shortage_date"] == str(today + timedelta(days=5))
    assert optimistic["earliest_shortage_date"] is None
    expected = body["scenarios"]["expected"]
    # Rent leaves -1,500 on day 5; the invoice is expected 7 days after its due date (day 10).
    assert expected["earliest_shortage_date"] == str(today + timedelta(days=5))
    assert expected["lowest_balance_paise"] == -150_000
    assert expected["closing_balance_paise"] == 50_000
    assert expected["confirmed_closing_balance_paise"] == -150_000
    assert len(conservative["timeline"]) == 16
    assert body["assumptions"]["rules"] and body["disclaimer"]
    csv = client.get(base(world, "/reports/cash-flow?format=csv&horizon_days=7"),
                     headers=world.auth("staff"))
    assert csv.headers["content-type"].startswith("text/csv")
    assert csv.text.splitlines()[0].startswith("date,opening_paise,opening_inr")


def test_ageing_and_outstanding_reports(client, session, world):
    today = s.TODAY()
    void_world_invoices(session, world)
    cust = s.customer(session, world.org_id, "Ageing Ltd")
    s.invoice(session, world.org_id, cust, 10_000, today + timedelta(days=1), number="AG-CUR")
    s.invoice(session, world.org_id, cust, 20_000, today - timedelta(days=10), number="AG-10")
    s.invoice(session, world.org_id, cust, 30_000, today - timedelta(days=45), number="AG-45")
    s.invoice(session, world.org_id, cust, 40_000, today - timedelta(days=120), number="AG-120")
    paid = s.invoice(session, world.org_id, cust, 50_000, today - timedelta(days=70))
    s.pay(session, world.org_id, paid, 50_000)
    sup = s.supplier(session, world.org_id)
    s.invoice(session, world.org_id, sup, 70_000, today - timedelta(days=65), kind="payable")
    session.commit()
    staff = world.auth("staff")
    report = client.get(base(world, "/reports/receivables-ageing"), headers=staff).json()
    totals = {b["bucket"]: b["outstanding_paise"] for b in report["buckets"]}
    assert totals == {"current": 10_000, "1_30": 20_000, "31_60": 30_000, "61_90": 0,
                      "90_plus": 40_000}
    payables = client.get(base(world, "/reports/payables-ageing"), headers=staff).json()
    assert {b["bucket"]: b["outstanding_paise"] for b in payables["buckets"]}["61_90"] == 70_000
    csv = client.get(base(world, "/reports/receivables-ageing?format=csv"), headers=staff).text
    assert "Ageing Ltd,100000,1000.00,10000,100.00,20000,200.00,30000,300.00,0,0.00,40000," \
           "400.00" in csv
    overdue = client.get(base(world, "/reports/outstanding-invoices?overdue_only=true"),
                         headers=staff).json()
    assert overdue["count"] == 3 and overdue["overdue_paise"] == 90_000
    commitments = client.get(base(world, "/reports/payment-commitments"), headers=staff)
    assert commitments.status_code == 200


def test_collections_and_reconciliation_reports(client, session, world):
    today = s.TODAY()
    cust = s.customer(session, world.org_id)
    inv = s.invoice(session, world.org_id, cust, 500_000, today)
    s.pay(session, world.org_id, inv, 120_000, method="upi")
    s.pay(session, world.org_id, inv, 30_000, method="cash")
    s.gateway_payment(session, world.org_id, cust, 45_000, s.at(today))
    s.bank_txn(session, world.org_id, world.users["owner"], 77_000, s.at(today))
    failed = Payment(organization_id=world.org_id, customer_id=cust.id, amount_paise=999,
                     method="upi", status="failed", external_reference="FAILED-1")
    session.add(failed)
    session.commit()
    staff = world.auth("staff")
    collections = client.get(base(world, "/reports/collections"), headers=staff).json()
    assert collections["net_collected_paise"] == 120_000 + 30_000 + 45_000
    assert collections["allocated_to_invoices_paise"] == 150_000
    assert collections["unapplied_paise"] == 45_000
    methods = {m["method"]: m["net_paise"] for m in collections["by_method"]}
    assert methods == {"cash": 30_000, "razorpay": 45_000, "upi": 120_000}
    recon = client.get(base(world, "/reports/reconciliation"), headers=staff).json()
    assert recon["open_unmatched_count"] == 1 and recon["open_unmatched_amount_paise"] == 77_000
    assert recon["unsettled_gateway_paise"] == 45_000
    assert client.get(base(world, "/reports/collections?date_from=2027-02-01&date_to=2027-01-01"),
                      headers=staff).status_code == 400
