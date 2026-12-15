"""Phase 5 test helpers. All names, references and amounts are fictional."""

import json
from datetime import timedelta

from app.services.common import business_today


def org_url(world, path: str) -> str:
    return f"/api/v1/organizations/{world.org_id}{path}"


def day(offset: int = -1) -> str:
    return (business_today() + timedelta(days=offset)).strftime("%d/%m/%Y")


def statement_csv(rows: list[tuple], preamble: bool = True) -> bytes:
    """rows: (date, narration, ref, debit, credit, balance) -> HDFC-like CSV."""
    lines = []
    if preamble:
        lines += ["Fictional Bank Ltd - Account Statement", "Account No: XXXX0001", ""]
    lines.append("Date,Narration,Chq./Ref.No.,Withdrawal Amt.,Deposit Amt.,Closing Balance")
    for date, narration, ref, debit, credit, balance in rows:
        lines.append(f'{date},"{narration}",{ref},"{debit}","{credit}","{balance}"')
    return ("\n".join(lines) + "\n").encode()


def upload(client, world, content: bytes, role: str = "accountant", mapping: dict | None = None,
           account: str = "ACC-0001", filename: str = "statement.csv",
           content_type: str = "text/csv"):
    data = {"account_identifier": account}
    if mapping is not None:
        data["column_mapping"] = json.dumps(mapping)
    return client.post(org_url(world, "/bank-statements"), headers=world.auth(role),
                       files={"file": (filename, content, content_type)}, data=data)


def import_rows(client, world, rows: list[tuple], **kwargs) -> list[dict]:
    response = upload(client, world, statement_csv(rows), **kwargs)
    assert response.status_code == 201, response.text
    import_id = response.json()["statement"]["id"]
    listed = client.get(org_url(world, f"/bank-transactions?import_id={import_id}"),
                        headers=world.auth("accountant")).json()["items"]
    return sorted(listed, key=lambda t: t["row_number"])


def balance(client, world, invoice_id) -> int:
    return client.get(org_url(world, f"/invoices/{invoice_id}/balance"),
                      headers=world.auth("accountant")).json()["outstanding_paise"]
