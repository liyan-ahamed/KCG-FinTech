"""Simulated financing, what-if isolation, Working Capital Rescue and an end-to-end scenario."""

from datetime import timedelta

import pytest
from sqlalchemy import func, select

from app.models import (
    AuditLog,
    FinancialObligation,
    FinancingOffer,
    FinancingRequest,
    InstalmentSchedule,
    Invoice,
    PaymentAgreement,
    PaymentAllocation,
)
from app.services.balances import invoice_balance
from tests import phase6_support as s

pytestmark = pytest.mark.usefixtures("settings_env")


def url(world, path):
    return f"/api/v1/organizations/{world.org_id}/finance{path}"


def void_world_invoices(session, world):
    for invoice_id in (world.invoice_id, world.second_invoice_id):
        session.get(Invoice, invoice_id).status = "void"
    session.flush()


def test_financing_candidates_exclude_unsuitable_invoices(client, session, world):
    today = s.TODAY()
    org = world.org_id
    cust = s.customer(session, org, "Eligible Buyer")
    good = s.invoice(session, org, cust, 2_000_000, today + timedelta(days=30), number="F-OK",
                     document=True)
    disputed = s.invoice(session, org, cust, 2_000_000, today + timedelta(days=30),
                         number="F-DSP", document=True)
    s.dispute(session, org, disputed)
    s.invoice(session, org, cust, 2_000_000, today + timedelta(days=30), number="F-VOID",
              status="void")
    s.invoice(session, org, cust, 2_000_000, today + timedelta(days=30), number="F-DRAFT",
              status="draft")
    paid = s.invoice(session, org, cust, 2_000_000, today + timedelta(days=30), number="F-PAID")
    s.pay(session, org, paid, 2_000_000)
    s.invoice(session, org, cust, 2_000_000, today - timedelta(days=45), number="F-OLD")
    s.invoice(session, org, cust, 500_000, today + timedelta(days=30), number="F-SMALL")
    renegotiated = s.invoice(session, org, cust, 2_000_000, today + timedelta(days=5),
                             number="F-AGR")
    s.agreement(session, org, renegotiated, [(today + timedelta(days=20), 2_000_000, 0,
                                              "pending")], kind="extension")
    session.commit()
    eligible = client.get(url(world, "/financing/candidates"), headers=world.auth("staff"))
    assert [c["invoice_number"] for c in eligible.json()["items"]] == ["F-OK"]
    assert eligible.json()["simulated"] and "not a lender" in eligible.json()["disclaimer"]
    everything = client.get(url(world, "/financing/candidates?include_ineligible=true"),
                            headers=world.auth("staff")).json()["items"]
    reasons = {c["invoice_number"]: [r["code"] for r in c["eligibility"]["reasons"]]
               for c in everything}
    assert reasons["F-DSP"] == ["disputed"]
    assert reasons["F-OLD"] == ["overdue_too_long"]
    assert reasons["F-SMALL"] == ["below_minimum"]
    assert reasons["F-AGR"] == ["renegotiated"]
    assert "F-VOID" not in reasons and "F-DRAFT" not in reasons and "F-PAID" not in reasons
    for number in ("F-VOID", "F-PAID", "F-DSP"):
        invoice_id = session.scalar(select(Invoice.id).where(Invoice.number == number))
        response = client.post(url(world, "/financing/requests"),
                               json={"invoice_id": str(invoice_id)}, headers=world.auth("admin"))
        assert response.status_code == 409, number
    assert good.id


def test_simulated_financing_request_lifecycle(client, session, world):
    today = s.TODAY()
    org = world.org_id
    cust = s.customer(session, org, "Lifecycle Buyer")
    inv = s.invoice(session, org, cust, 10_000_000, today + timedelta(days=45), number="F-LC")
    session.commit()
    admin = world.auth("admin")
    created = client.post(url(world, "/financing/requests"), json={"invoice_id": str(inv.id)},
                          headers=admin)
    assert created.status_code == 201, created.text
    body = created.json()
    request_id = body["request"]["id"]
    assert body["request"]["status"] == "draft" and body["simulated"]
    assert body["request"]["requested_paise"] == 9_000_000  # indicative max: 90%
    assert not body["request"]["document_check"]["complete"]
    # Overlapping commitments on the same invoice are refused.
    assert client.post(url(world, "/financing/requests"), json={"invoice_id": str(inv.id)},
                       headers=admin).status_code == 409
    # Offers need complete supporting documents.
    assert client.post(url(world, f"/financing/requests/{request_id}/offers"),
                       headers=admin).status_code == 409
    from app.models import FinancialDocument
    session.add(FinancialDocument(organization_id=org, invoice_id=inv.id, storage_key="k/x",
                                  filename="invoice.pdf", content_type="application/pdf",
                                  sha256="1" * 64))
    session.commit()
    offers = client.post(url(world, f"/financing/requests/{request_id}/offers"), headers=admin)
    assert offers.status_code == 200, offers.text
    detail = offers.json()
    assert detail["request"]["status"] == "offers_generated"
    by_profile = {o["profile_code"]: o for o in detail["offers"]}
    b = by_profile["illustrative_b"]
    assert (b["advance_paise"], b["interest_paise"], b["processing_fee_paise"],
            b["net_disbursal_paise"]) == (8_500_000, 230_548, 63_750, 8_205_702)
    assert by_profile["illustrative_c"]["advance_paise"] == 9_000_000
    assert detail["comparison"]["lowest_cost_offer_id"] == by_profile["illustrative_a"]["id"]
    assert detail["comparison"]["highest_net_disbursal_offer_id"] == \
        by_profile["illustrative_c"]["id"]
    assert client.post(url(world, f"/financing/requests/{request_id}/submit-simulation"),
                       headers=admin).status_code == 409  # select first
    chosen = client.post(url(world, f"/financing/requests/{request_id}/select-offer"),
                         json={"offer_id": b["id"]}, headers=admin).json()
    assert chosen["request"]["selected_offer_id"] == b["id"]
    statuses = {o["profile_code"]: o["status"] for o in chosen["offers"]}
    assert statuses == {"illustrative_a": "declined", "illustrative_b": "selected",
                        "illustrative_c": "declined"}
    submitted = client.post(url(world, f"/financing/requests/{request_id}/submit-simulation"),
                            headers=admin).json()
    assert submitted["request"]["status"] == "simulated_submitted"
    assert "Nothing was sent" in submitted["request"]["status_reason"]
    # The real invoice is untouched by any of this.
    assert invoice_balance(session, org, inv.id).outstanding_paise == 10_000_000
    withdrawn = client.post(url(world, f"/financing/requests/{request_id}/withdraw"),
                            json={"reason": "Customer paid early"}, headers=admin).json()
    assert withdrawn["request"]["status"] == "withdrawn"
    again = client.post(url(world, "/financing/requests"), json={"invoice_id": str(inv.id)},
                        headers=admin)
    assert again.status_code == 201  # no longer committed
    assert client.post(url(world, "/financing/requests"), json={"invoice_id": str(inv.id)},
                       headers=world.auth("staff")).status_code == 403
    history = session.scalars(select(AuditLog.action).where(
        AuditLog.entity_type == "financing_requests", AuditLog.entity_id == request_id)).all()
    assert "financing_request.simulated_submitted" in history


def test_financing_rechecks_eligibility(client, session, world):
    today = s.TODAY()
    cust = s.customer(session, world.org_id)
    inv = s.invoice(session, world.org_id, cust, 3_000_000, today + timedelta(days=20),
                    document=True)
    session.commit()
    admin = world.auth("admin")
    request_id = client.post(url(world, "/financing/requests"),
                             json={"invoice_id": str(inv.id)}, headers=admin).json()["request"]["id"]
    s.dispute(session, world.org_id, inv)
    session.commit()
    response = client.post(url(world, f"/financing/requests/{request_id}/offers"), headers=admin)
    assert response.status_code == 409 and "dispute" in response.json()["detail"]
    view = client.get(url(world, f"/financing/requests/{request_id}"),
                      headers=world.auth("staff")).json()
    assert [r["code"] for r in view["requires_attention"]] == ["disputed"]
    assert client.get(f"/api/v1/organizations/{world.other_org_id}/finance/financing/requests/"
                      f"{request_id}", headers=world.foreign_auth()).status_code == 404


def _state(session, org):
    """Everything a simulation must never change."""
    invoices = session.scalars(select(Invoice).where(Invoice.organization_id == org)).all()
    return {
        "balances": {i.id: invoice_balance(session, org, i.id).outstanding_paise
                     for i in invoices},
        "invoices": {i.id: (i.status, i.due_date, i.total_paise) for i in invoices},
        "obligations": {o.id: (o.status, o.due_date, o.amount_paise) for o in session.scalars(
            select(FinancialObligation).where(FinancialObligation.organization_id == org))},
        "counts": tuple(session.scalar(select(func.count()).select_from(m)) for m in (
            FinancingRequest, FinancingOffer, PaymentAgreement, InstalmentSchedule,
            PaymentAllocation, AuditLog, FinancialObligation)),
    }


def test_what_if_simulation_never_modifies_records(client, session, world):
    today = s.TODAY()
    org = world.org_id
    s.bank_balance(session, org, 1_000_000, s.at(today))
    cust = s.customer(session, org, "Sim Buyer")
    inv = s.invoice(session, org, cust, 2_000_000, today + timedelta(days=10), document=True)
    rent = s.obligation(session, org, 400_000, today + timedelta(days=6), is_deferrable=True,
                        max_deferral_days=10)
    salary = s.obligation(session, org, 900_000, today + timedelta(days=7), category="salary")
    session.commit()
    before = _state(session, org)
    adjustments = [
        {"type": "delayed_customer_payment", "invoice_id": str(inv.id), "delay_days": 20},
        {"type": "partial_collection", "invoice_id": str(world.invoice_id),
         "percent_bps": 5_000, "date": str(today + timedelta(days=2))},
        {"type": "equipment_purchase", "amount_paise": 300_000,
         "date": str(today + timedelta(days=3))},
        {"type": "additional_employee", "monthly_cost_paise": 250_000,
         "start_date": str(today + timedelta(days=1)), "months": 2},
        {"type": "unexpected_expense", "amount_paise": 50_000, "date": str(today)},
        {"type": "early_payment_discount", "invoice_id": str(world.second_invoice_id),
         "discount_bps": 200, "pay_by": str(today + timedelta(days=2))},
        {"type": "invoice_financing", "invoice_id": str(inv.id)},
        {"type": "reschedule_obligation", "obligation_id": str(rent.id),
         "new_date": str(today + timedelta(days=16))},
    ]
    response = client.post(url(world, "/simulations"),
                           json={"horizon_days": 30, "adjustments": adjustments},
                           headers=world.auth("accountant"))
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["persisted"] is False
    assert len(body["baseline"]["timeline"]) == len(body["simulated"]["timeline"]) == 31
    applied = {a["type"]: a for a in body["adjustments_applied"]}
    assert applied["partial_collection"]["collected_paise"] == 50_000
    assert applied["early_payment_discount"]["discount_paise"] == 1_000
    assert applied["invoice_financing"]["advance_paise"] == 1_700_000
    assert applied["reschedule_obligation"]["permissible"] is True
    diff = body["difference"]
    assert diff["closing_balance_paise"] == (body["simulated"]["closing_balance_paise"]
                                             - body["baseline"]["closing_balance_paise"])
    first = body["difference"]["timeline"][0]
    assert first["difference_paise"] == -50_000  # the unexpected expense today
    # Salaries cannot be rescheduled in a simulation unless explicitly marked impermissible.
    refused = client.post(url(world, "/simulations"), json={"adjustments": [
        {"type": "reschedule_obligation", "obligation_id": str(salary.id),
         "new_date": str(today + timedelta(days=20))}]}, headers=world.auth("accountant"))
    assert refused.status_code == 400
    assert _state(session, org) == before
    assert client.post(url(world, "/simulations"), json={"adjustments": adjustments},
                       headers=world.auth("staff")).status_code == 403


def test_kaveri_textiles_delayed_payments_create_a_shortage_that_rescue_reduces(
        client, session, world):
    """Fictional scenario: Kaveri Textiles, a small Tiruppur garment exporter.

    Rs 3,00,000 in the bank. Salaries of Rs 4,50,000 fall due in 4 days and yarn of Rs 2,00,000
    in 9 days. Sundaram Retail's Rs 6,00,000 invoice is 20 days overdue and Lotus Mart's
    Rs 5,00,000 invoice is due in 25 days, so delayed collections leave a gap.
    """
    today = s.TODAY()
    org = world.org_id
    void_world_invoices(session, world)
    s.bank_balance(session, org, 30_000_000, s.at(today))
    sundaram = s.customer(session, org, "Sundaram Retail")
    lotus = s.customer(session, org, "Lotus Mart")
    overdue = s.invoice(session, org, sundaram, 60_000_000, today - timedelta(days=20),
                        number="KT-1041")
    upcoming = s.invoice(session, org, lotus, 50_000_000, today + timedelta(days=25),
                         number="KT-1058", document=True)
    s.obligation(session, org, 45_000_000, today + timedelta(days=4), category="salary")
    yarn = s.obligation(session, org, 20_000_000, today + timedelta(days=9),
                        category="supplier", is_deferrable=True, max_deferral_days=21)
    session.commit()
    before = _state(session, org)

    forecast = client.get(url(world, "/cash-flow?horizon_days=30"),
                          headers=world.auth("owner")).json()
    expected = forecast["scenarios"]["expected"]
    assert expected["earliest_shortage_date"] == str(today + timedelta(days=4))
    assert expected["shortage_amount_paise"] == 15_000_000
    assert expected["lowest_balance_paise"] == -35_000_000  # after salaries and yarn

    plan = client.get(url(world, "/rescue?horizon_days=30"), headers=world.auth("owner"))
    assert plan.status_code == 200, plan.text
    plan = plan.json()
    assert plan["shortage_detected"]
    options = {o["type"]: o for o in plan["options"]}
    assert set(options) >= {"prioritize_overdue", "reschedule_expense",
                            "early_payment_discount", "simulated_financing"}
    overdue_option = options["prioritize_overdue"]
    assert overdue_option["related"]["invoice_number"] == "KT-1041"
    assert overdue_option["amount_paise"] == 60_000_000
    assert overdue_option["effect"]["after"]["lowest_balance_paise"] > -35_000_000
    deferral = options["reschedule_expense"]
    assert deferral["related"]["obligation_id"] == str(yarn.id)
    assert deferral["related"]["proposed_due_date"] == str(today + timedelta(days=30))
    financing_option = options["simulated_financing"]
    assert financing_option["related"]["invoice_number"] == "KT-1058"
    assert "not a lender" in " ".join(financing_option["risks"])
    assert financing_option["effect"]["shortfall_reduction_paise"] > 0
    for option in plan["options"]:
        assert option["automatically_executed"] is False
        assert option["assumptions"] and option["risks"] and option["expected_date"]
    combos = {c["name"]: c for c in plan["combinations"]}
    everything = combos["all_including_simulated_financing"]
    assert everything["includes_simulated_financing"]
    assert everything["effect"]["after"]["max_shortfall_paise"] < \
        plan["baseline"]["max_shortfall_paise"]
    # Each invoice appears in at most one strategy within a combination.
    picked = [o for o in plan["options"] if o["id"] in everything["option_ids"]]
    invoice_ids = [o["related"].get("invoice_id") for o in picked if o["related"].get(
        "invoice_id")]
    assert len(invoice_ids) == len(set(invoice_ids))
    assert "lowest_cost_to_close_gap" in combos

    # Simulating the recovery: Sundaram pays in 3 days and Lotus Mart's invoice is financed.
    simulated = client.post(url(world, "/simulations"), json={"horizon_days": 30, "adjustments": [
        {"type": "partial_collection", "invoice_id": str(overdue.id), "percent_bps": 10_000,
         "date": str(today + timedelta(days=3))},
        {"type": "invoice_financing", "invoice_id": str(upcoming.id),
         "profile_code": "illustrative_a", "disbursal_date": str(today + timedelta(days=3))},
    ]}, headers=world.auth("owner")).json()
    assert simulated["baseline"]["earliest_shortage_date"] == str(today + timedelta(days=4))
    assert simulated["simulated"]["earliest_shortage_date"] is None
    assert simulated["difference"]["max_shortfall_paise"] == -35_000_000
    # Nothing about the business's real records changed.
    assert _state(session, org) == before


def test_rescue_reports_no_options_without_shortage(client, session, world):
    s.bank_balance(session, world.org_id, 100_000_000, s.at(s.TODAY()))
    session.commit()
    plan = client.get(url(world, "/rescue"), headers=world.auth("admin")).json()
    assert plan["shortage_detected"] is False and plan["options"] == []
    assert client.get(url(world, "/rescue"), headers=world.auth("staff")).status_code == 403
