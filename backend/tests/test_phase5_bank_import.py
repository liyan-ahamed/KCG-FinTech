"""Bank statement CSV import: parsing, validation, classification and idempotency."""

from uuid import uuid4

import pytest

from app.services.bank_import import (
    ParsedRow,
    classify,
    extract_reference,
    fingerprint,
    parse_amount,
    parse_date,
)
from tests.phase5_support import day, org_url, statement_csv, upload


@pytest.mark.parametrize("raw,expected", [
    ("1,23,456.50", 12_345_650), ("500", 50_000), ("(250.00)", -25_000), ("75.5 CR", 7_550),
    ("75.50 DR", -7_550), ("INR 10.05", 1_005), ("₹ 1,000", 100_000), ("", None),
    ("-", None), ("-12.34", -1_234)])
def test_parse_amount(raw, expected):
    assert parse_amount(raw) == expected


@pytest.mark.parametrize("raw", ["12.345", "abc", "1e5", "10..2"])
def test_parse_amount_rejects_invalid(raw):
    with pytest.raises(ValueError):
        parse_amount(raw)


def test_parse_date_formats():
    formats = ["%d/%m/%Y", "%Y-%m-%d", "%d-%b-%Y"]
    assert parse_date("05/11/2026", formats).isoformat() == "2026-11-05"
    assert parse_date("2026-11-05", formats).isoformat() == "2026-11-05"
    assert parse_date("05-Nov-2026", formats).isoformat() == "2026-11-05"
    assert parse_date("05/11/2026 10:15:00", formats).isoformat() == "2026-11-05"
    with pytest.raises(ValueError):
        parse_date("31/02/2026", formats)


def test_classification_and_reference_extraction():
    assert classify(-100, "ATM WDL") == "debit"
    assert classify(100, "RAZORPAY SOFTWARE PVT LTD SETTLEMENT") == "gateway_settlement"
    assert classify(100, "BY CASH DEPOSIT BRANCH 12") == "cash_deposit"
    assert classify(100, "UPI/634512345678/BLUE LOTUS/INV-100") == "customer_receipt"
    assert extract_reference("UPI/634512345678/BLUE LOTUS") == "634512345678"
    assert extract_reference("NEFT-SBIN0012345678-BLUE LOTUS") == "SBIN0012345678"
    assert extract_reference("SALARY") is None


def test_fingerprint_is_stable_and_account_scoped():
    from datetime import date
    org = uuid4()
    row = ParsedRow(2, date(2026, 12, 1), "UPI/1/X", 10_000, "1", "ACC-1", None)
    other_account = ParsedRow(2, date(2026, 12, 1), "UPI/1/X", 10_000, "1", "ACC-2", None)
    assert fingerprint(org, row, 1) == fingerprint(org, row, 1)
    assert fingerprint(org, row, 1) != fingerprint(org, row, 2)
    assert fingerprint(org, row, 1) != fingerprint(org, other_account, 1)
    assert fingerprint(org, row, 1) != fingerprint(uuid4(), row, 1)


def test_import_normalizes_classifies_and_balances(client, world):
    content = statement_csv([
        (day(-3), "UPI/634512345678/BLUE LOTUS/INV-100", "634512345678", "", "1,000.00",
         "11,000.00"),
        (day(-2), "RAZORPAY SOFTWARE PVT LTD SETTL", "RZPSETL0001", "", "490.00", "11,490.00"),
        (day(-2), "BY CASH DEPOSIT", "CSH0001", "", "200.00", "11,690.00"),
        (day(-1), "NEFT RENT PAYMENT", "N0001", "5,000.00", "", "6,690.00")])
    response = upload(client, world, content)
    assert response.status_code == 201, response.text
    statement = response.json()["statement"]
    assert statement["row_count"] == 4 and statement["imported_count"] == 4
    assert statement["opening_balance_paise"] == 1_000_000
    assert statement["closing_balance_paise"] == 669_000
    assert response.json()["duplicate_file"] is False
    items = client.get(org_url(world, "/bank-transactions"),
                       headers=world.auth("auditor") if "auditor" in world.users
                       else world.auth("staff")).json()["items"]
    by_ref = {t["reference"]: t for t in items}
    assert by_ref["634512345678"]["classification"] == "customer_receipt"
    assert by_ref["634512345678"]["amount_paise"] == 100_000
    assert by_ref["634512345678"]["status"] == "unmatched"
    assert by_ref["RZPSETL0001"]["classification"] == "gateway_settlement"
    assert by_ref["CSH0001"]["classification"] == "cash_deposit"
    assert by_ref["N0001"]["classification"] == "debit"
    assert by_ref["N0001"]["status"] == "ignored" and by_ref["N0001"]["amount_paise"] < 0
    review = client.get(org_url(world, "/bank-transactions?needs_review=true"),
                        headers=world.auth("accountant")).json()["items"]
    assert [t["reference"] for t in review] == ["634512345678"]


def test_duplicate_file_and_overlapping_statement_are_idempotent(client, world):
    rows = [(day(-3), "UPI/111122223333/BLUE LOTUS", "111122223333", "", "100.00", "1,100.00"),
            (day(-2), "UPI/444455556666/GREEN LEAF", "444455556666", "", "50.00", "1,150.00")]
    first = upload(client, world, statement_csv(rows))
    assert first.status_code == 201
    again = upload(client, world, statement_csv(rows))
    assert again.status_code == 201 and again.json()["duplicate_file"] is True
    assert again.json()["statement"]["id"] == first.json()["statement"]["id"]
    overlapping = rows[1:] + [(day(-1), "IMPS 777788889999 GREEN LEAF", "777788889999", "",
                               "25.00", "1,175.00")]
    third = upload(client, world, statement_csv(overlapping, preamble=False))
    assert third.status_code == 201
    assert third.json()["statement"]["imported_count"] == 1
    assert third.json()["statement"]["duplicate_count"] == 1
    total = client.get(org_url(world, "/bank-transactions?limit=200"),
                       headers=world.auth("accountant")).json()["items"]
    assert len(total) == 3


def test_identical_rows_without_balance_are_kept_but_reimport_is_not_duplicated(client, world):
    mapping = {"date": "Date", "description": "Narration", "amount": "Amount"}
    body = f"Date,Narration,Amount\n{day(-1)},SHOP CHARGE,-10.00\n{day(-1)},SHOP CHARGE,-10.00\n"
    first = upload(client, world, body.encode(), mapping=mapping)
    assert first.json()["statement"]["imported_count"] == 2
    # Same movements in a re-export with a different header layout: no new rows.
    body2 = f"Date,Amount,Narration\n{day(-1)},-10.00,SHOP CHARGE\n{day(-1)},-10.00,SHOP CHARGE\n"
    second = upload(client, world, body2.encode(), mapping=mapping)
    assert second.json()["statement"]["imported_count"] == 0
    assert second.json()["statement"]["duplicate_count"] == 2


def test_invalid_rows_reported_and_running_balance_checked(client, world):
    content = statement_csv([
        (day(-2), "UPI/123412341234/BLUE LOTUS", "123412341234", "", "10.00", "110.00"),
        ("not-a-date", "BAD DATE", "X1", "", "10.00", "120.00"),
        (day(-1), "BOTH SIDES", "X2", "5.00", "5.00", "120.00"),
        (day(-1), "NO AMOUNT", "X3", "", "", "120.00"),
        (day(-1), "UPI/999988887777/GREEN LEAF", "999988887777", "", "10.00", "999.00")])
    response = upload(client, world, content)
    statement = response.json()["statement"]
    assert statement["imported_count"] == 2 and statement["rejected_count"] == 3
    errors = [e for e in statement["errors"] if "error" in e]
    assert {e["row"] for e in errors} == {6, 7, 8}
    assert any("warning" in e for e in statement["errors"])
    assert response.json()["warnings"]


def test_structure_format_size_and_role_validation(client, world, monkeypatch):
    assert upload(client, world, b"foo,bar\n1,2\n").status_code == 400
    assert upload(client, world, b"PK\x03\x04xlsx", content_type="application/vnd.ms-excel"
                  ).status_code == 400
    assert upload(client, world, b"Date,Narration\n", content_type="application/pdf"
                  ).status_code == 400
    bad_mapping = {"date": "Date", "description": "Narration", "credit": "Missing"}
    assert upload(client, world, statement_csv([(day(), "X", "", "", "1.00", "1.00")]),
                  mapping=bad_mapping).status_code == 400
    assert upload(client, world, statement_csv([]), role="accountant").status_code == 400
    assert upload(client, world, statement_csv([(day(), "X", "", "", "1.00", "1.00")]),
                  role="staff").status_code == 403
    invalid_json = client.post(org_url(world, "/bank-statements"),
                               headers=world.auth("accountant"),
                               files={"file": ("s.csv", b"a", "text/csv")},
                               data={"column_mapping": "{not json"})
    assert invalid_json.status_code == 422
    monkeypatch.setenv("MAX_STATEMENT_UPLOAD_BYTES", "100")
    from app.core.config import get_settings
    get_settings.cache_clear()
    big = statement_csv([(day(), "X" * 200, "", "", "1.00", "1.00")])
    assert upload(client, world, big).status_code == 413


def test_custom_mapping_signed_amount_and_iso_dates(client, world):
    mapping = {"date": "Value Dt", "description": "Particulars", "amount": "Amt (INR)",
               "reference": "UTR", "date_formats": ["%Y-%m-%d"]}
    from app.services.common import business_today
    today = business_today().isoformat()
    body = (f"Value Dt;Particulars;Amt (INR);UTR\n{today};NEFT FROM BLUE LOTUS;2500.00;"
            f"SBIN0001112223\n{today};BANK CHARGES;-11.80;\n").encode()
    response = upload(client, world, body, mapping=mapping)
    assert response.status_code == 201, response.text
    assert response.json()["statement"]["imported_count"] == 2


def test_tenant_isolation_on_bank_data(client, world):
    response = upload(client, world, statement_csv([(day(), "UPI/1/X", "123456789012", "",
                                                     "1.00", "1.00")]))
    import_id = response.json()["statement"]["id"]
    foreign = client.get(org_url(world, f"/bank-statements/{import_id}"),
                         headers=world.foreign_auth())
    assert foreign.status_code == 404
    other_org = client.get(f"/api/v1/organizations/{world.other_org_id}/bank-statements/"
                           f"{import_id}", headers=world.foreign_auth())
    assert other_org.status_code == 404


def test_unquoted_thousands_separator_is_rejected_not_misread(client, world):
    body = ("Date,Narration,Ref,Withdrawal Amt.,Deposit Amt.,Closing Balance\n"
            f"{day(-1)},UPI/123123123123/BLUE LOTUS,123123123123,,1,000.00,5000.00\n").encode()
    statement = upload(client, world, body).json()["statement"]
    assert statement["imported_count"] == 0 and statement["rejected_count"] == 1
    assert "more columns" in statement["errors"][0]["error"]
