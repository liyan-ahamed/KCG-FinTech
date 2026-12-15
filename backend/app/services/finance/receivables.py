"""Open receivable and payable invoices with derived balances, and ageing buckets.

Outstanding = total + approved adjustments - active allocations (the Phase 2 rule). Payments
are never added on top of allocations, so a payment is counted against an invoice once.
"""

from dataclasses import dataclass
from datetime import date
from uuid import UUID

from sqlalchemy import exists, select
from sqlalchemy.orm import Session

from app.models import Customer, Dispute, Invoice, PaymentAgreement, Supplier
from app.services.invoices import adjusted_expr, paid_expr, payment_status

UNRESOLVED_DISPUTE_STATUSES = ("open", "reviewing", "awaiting_customer")

AGEING_BUCKETS = (("current", None, 0), ("1_30", 1, 30), ("31_60", 31, 60),
                  ("61_90", 61, 90), ("90_plus", 91, None))
AGEING_LABELS = {"current": "Not yet due", "1_30": "1-30 days overdue",
                 "31_60": "31-60 days overdue", "61_90": "61-90 days overdue",
                 "90_plus": "Over 90 days overdue"}


@dataclass(frozen=True)
class OpenInvoice:
    id: UUID
    number: str
    kind: str
    party_id: UUID
    party_name: str
    issue_date: date | None
    due_date: date | None
    total_paise: int
    adjustments_paise: int
    paid_paise: int
    outstanding_paise: int
    payment_status: str
    has_unresolved_dispute: bool
    active_agreement_id: UUID | None
    active_agreement_kind: str | None

    def days_past_due(self, on: date) -> int:
        return (on - self.due_date).days if self.due_date else 0

    def is_overdue(self, on: date) -> bool:
        return bool(self.due_date and self.due_date < on and self.outstanding_paise > 0)

    def as_dict(self, on: date) -> dict:
        return {"invoice_id": self.id, "invoice_number": self.number, "kind": self.kind,
                "party_id": self.party_id, "party_name": self.party_name,
                "issue_date": self.issue_date, "due_date": self.due_date,
                "total_paise": self.total_paise, "adjustments_paise": self.adjustments_paise,
                "paid_paise": self.paid_paise, "outstanding_paise": self.outstanding_paise,
                "payment_status": self.payment_status,
                "days_past_due": max(self.days_past_due(on), 0),
                "is_overdue": self.is_overdue(on), "ageing_bucket": ageing_bucket(self, on),
                "has_unresolved_dispute": self.has_unresolved_dispute,
                "active_agreement_id": self.active_agreement_id,
                "active_agreement_kind": self.active_agreement_kind}


def ageing_bucket(invoice: OpenInvoice, on: date) -> str:
    days = invoice.days_past_due(on)
    for code, low, high in AGEING_BUCKETS:
        if (low is None or days >= low) and (high is None or days <= high):
            return code
    return "current"


def open_invoices(session: Session, organization_id: UUID, kind: str = "receivable", *,
                  include_settled: bool = False, invoice_ids: list[UUID] | None = None
                  ) -> list[OpenInvoice]:
    """Issued invoices of one kind with derived balances; settled ones only when asked."""
    party = Customer if kind == "receivable" else Supplier
    party_id_col = Invoice.customer_id if kind == "receivable" else Invoice.supplier_id
    dispute_open = exists().where(Dispute.organization_id == Invoice.organization_id,
                                  Dispute.invoice_id == Invoice.id,
                                  Dispute.status.in_(UNRESOLVED_DISPUTE_STATUSES))
    statement = (select(Invoice, party.name, paid_expr, adjusted_expr, dispute_open,
                        PaymentAgreement.id, PaymentAgreement.kind)
                 .join(party, (party.organization_id == Invoice.organization_id)
                       & (party.id == party_id_col))
                 .outerjoin(PaymentAgreement,
                            (PaymentAgreement.organization_id == Invoice.organization_id)
                            & (PaymentAgreement.invoice_id == Invoice.id)
                            & (PaymentAgreement.status == "accepted"))
                 .where(Invoice.organization_id == organization_id, Invoice.kind == kind,
                        Invoice.status == "issued")
                 .order_by(Invoice.due_date.asc().nulls_last(), Invoice.number))
    if invoice_ids is not None:
        statement = statement.where(Invoice.id.in_(invoice_ids))
    result = []
    for invoice, name, paid, adjusted, disputed, agreement_id, agreement_kind in \
            session.execute(statement):
        paid, adjusted = int(paid), int(adjusted)
        outstanding = max(invoice.total_paise + adjusted - paid, 0)
        if outstanding <= 0 and not include_settled:
            continue
        result.append(OpenInvoice(
            id=invoice.id, number=invoice.number, kind=kind, party_id=party_id_col_value(invoice),
            party_name=name, issue_date=invoice.issue_date, due_date=invoice.due_date,
            total_paise=invoice.total_paise, adjustments_paise=adjusted, paid_paise=paid,
            outstanding_paise=outstanding,
            payment_status=payment_status(invoice.total_paise, adjusted, paid),
            has_unresolved_dispute=bool(disputed), active_agreement_id=agreement_id,
            active_agreement_kind=agreement_kind))
    return result


def party_id_col_value(invoice: Invoice) -> UUID:
    return invoice.customer_id if invoice.kind == "receivable" else invoice.supplier_id


def ageing(invoices: list[OpenInvoice], on: date) -> dict:
    """Bucket totals plus per-party rows; suitable for stacked bar charts."""
    buckets = {code: {"bucket": code, "label": AGEING_LABELS[code], "count": 0,
                      "outstanding_paise": 0} for code, _, _ in AGEING_BUCKETS}
    parties: dict[UUID, dict] = {}
    for invoice in invoices:
        code = ageing_bucket(invoice, on)
        buckets[code]["count"] += 1
        buckets[code]["outstanding_paise"] += invoice.outstanding_paise
        row = parties.setdefault(invoice.party_id, {
            "party_id": invoice.party_id, "party_name": invoice.party_name,
            "total_outstanding_paise": 0, **{c: 0 for c, _, _ in AGEING_BUCKETS}})
        row[code] += invoice.outstanding_paise
        row["total_outstanding_paise"] += invoice.outstanding_paise
    party_rows = sorted(parties.values(),
                        key=lambda r: (-r["total_outstanding_paise"], r["party_name"]))
    return {"as_of": on, "buckets": list(buckets.values()),
            "total_outstanding_paise": sum(i.outstanding_paise for i in invoices),
            "invoice_count": len(invoices), "by_party": party_rows}
