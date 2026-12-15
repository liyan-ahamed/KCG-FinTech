"""Invoice serialization shared by invoice, party and portal routes."""

from uuid import UUID

from sqlalchemy import Select
from sqlalchemy.orm import Session

from app.api.pagination import paginate
from app.models import Invoice
from app.schemas.business import InvoiceItemResponse, InvoiceResponse
from app.services import invoices as svc

BASE_FIELDS = [f for f in InvoiceResponse.model_fields
               if f not in {"paid_paise", "adjustments_paise", "outstanding_paise",
                            "payment_status", "dispute_status", "is_overdue"}]


def summarize(db: Session, organization_id: UUID, items: list[Invoice]) -> list[dict]:
    ids = [i.id for i in items]
    amounts = svc.balances(db, organization_id, ids)
    disputes = svc.dispute_statuses(db, organization_id, ids)
    out = []
    for invoice in items:
        paid, adjustments = amounts.get(invoice.id, (0, 0))
        base = {f: getattr(invoice, f) for f in BASE_FIELDS}
        out.append({**base, **svc.derived_fields(invoice, paid, adjustments,
                                                 disputes.get(invoice.id))})
    return out


def detail(db: Session, invoice: Invoice) -> dict:
    (summary,) = summarize(db, invoice.organization_id, [invoice])
    summary["items"] = [InvoiceItemResponse.model_validate(i).model_dump()
                        for i in svc.load_items(db, invoice)]
    summary["payments"] = svc.payment_history(db, invoice.organization_id, invoice.id)
    return summary


def invoice_page(db: Session, organization_id: UUID, stmt: Select, limit: int,
                 cursor: str | None) -> dict:
    rows, next_cursor = paginate(db, stmt, Invoice, limit, cursor)
    return {"items": summarize(db, organization_id, [r[0] for r in rows]),
            "next_cursor": next_cursor}
