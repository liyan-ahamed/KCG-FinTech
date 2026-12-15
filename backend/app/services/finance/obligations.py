"""Upcoming financial obligations (salaries, rent, suppliers, utilities, loans, other).

A supplier invoice is projected on its own. An obligation may represent it only through an
explicit `invoice_id` link, which then replaces the invoice in projections. An unlinked supplier
obligation that looks like an outstanding payable invoice is refused unless the caller confirms
it is not a duplicate.
"""

from datetime import date, timedelta
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import FinancialObligation, Invoice, Supplier
from app.models.business import NON_DEFERRABLE_CATEGORIES
from app.services.common import (
    Actor,
    BadRequest,
    Conflict,
    NotFound,
    audit,
    now,
    snapshot,
)
from app.services.finance.receivables import open_invoices
from app.services.instalments import add_months

DUPLICATE_WINDOW_DAYS = 7
EDITABLE = ("description", "due_date", "amount_paise", "category", "recurrence",
            "recurrence_end_date", "is_deferrable", "max_deferral_days", "notes", "supplier_id",
            "reference")


def get(session: Session, organization_id: UUID, obligation_id: UUID, *,
        lock: bool = False) -> FinancialObligation:
    statement = select(FinancialObligation).where(
        FinancialObligation.organization_id == organization_id,
        FinancialObligation.id == obligation_id)
    if lock:
        statement = statement.with_for_update()
    obligation = session.scalar(statement)
    if obligation is None:
        raise NotFound("Obligation not found")
    return obligation


def _validate(session: Session, organization_id: UUID, obligation: FinancialObligation,
              confirm_not_duplicate: bool) -> list[str]:
    warnings: list[str] = []
    if obligation.category in NON_DEFERRABLE_CATEGORIES and obligation.is_deferrable:
        raise BadRequest(f"{obligation.category.replace('_', ' ').title()} obligations cannot "
                         "be marked deferrable")
    if not obligation.is_deferrable:
        obligation.max_deferral_days = 0
    if obligation.recurrence_end_date and obligation.recurrence_end_date < obligation.due_date:
        raise BadRequest("recurrence_end_date must not be before due_date")
    if obligation.recurrence == "none":
        obligation.recurrence_end_date = None
    if obligation.supplier_id is not None and session.scalar(
            select(Supplier.id).where(Supplier.organization_id == organization_id,
                                      Supplier.id == obligation.supplier_id)) is None:
        raise NotFound("Supplier not found")
    if obligation.invoice_id is not None:
        invoice = session.scalar(select(Invoice).where(
            Invoice.organization_id == organization_id, Invoice.id == obligation.invoice_id))
        if invoice is None:
            raise NotFound("Invoice not found")
        if invoice.kind != "payable" or invoice.status != "issued":
            raise BadRequest("Only issued payable (supplier) invoices can be linked")
        if obligation.recurrence != "none":
            raise BadRequest("An obligation linked to an invoice cannot recur")
        (payable,) = open_invoices(session, organization_id, "payable", include_settled=True,
                                   invoice_ids=[invoice.id])
        if payable.outstanding_paise <= 0:
            raise Conflict("The linked supplier invoice has no outstanding balance")
        if obligation.amount_paise > payable.outstanding_paise:
            raise BadRequest("Obligation amount exceeds the supplier invoice outstanding "
                             "balance")
        obligation.supplier_id = invoice.supplier_id
        obligation.category = "supplier"
    elif obligation.category == "supplier" and obligation.supplier_id is not None:
        window = timedelta(days=DUPLICATE_WINDOW_DAYS)
        lookalikes = [p for p in open_invoices(session, organization_id, "payable")
                      if p.party_id == obligation.supplier_id
                      and p.outstanding_paise == obligation.amount_paise
                      and (p.due_date is None or abs(p.due_date - obligation.due_date) <= window)]
        if lookalikes and not confirm_not_duplicate:
            numbers = ", ".join(p.number for p in lookalikes)
            raise Conflict(f"This looks like supplier invoice {numbers}, which is already "
                           "projected. Link it with invoice_id, or set confirm_not_duplicate.")
        if lookalikes:
            warnings.append("Confirmed as separate from similar supplier invoices: "
                            + ", ".join(p.number for p in lookalikes))
    return warnings


def create(session: Session, organization_id: UUID, actor: Actor, data: dict,
           confirm_not_duplicate: bool = False) -> tuple[FinancialObligation, list[str]]:
    if data.get("reference"):
        existing = session.scalar(select(FinancialObligation).where(
            FinancialObligation.organization_id == organization_id,
            FinancialObligation.reference == data["reference"]))
        if existing is not None:
            return existing, [("An obligation with this reference already exists; returned it "
                              "unchanged.")]
    obligation = FinancialObligation(organization_id=organization_id, status="planned",
                                     created_by=actor.user_id, **data)
    warnings = _validate(session, organization_id, obligation, confirm_not_duplicate)
    session.add(obligation)
    try:
        session.flush()
    except IntegrityError as exc:
        raise Conflict("This supplier invoice is already linked to another obligation") from exc
    audit(session, organization_id, actor, "obligation.created", obligation, None)
    return obligation, warnings


def update(session: Session, organization_id: UUID, obligation_id: UUID, actor: Actor,
           changes: dict, confirm_not_duplicate: bool = False
           ) -> tuple[FinancialObligation, list[str]]:
    obligation = get(session, organization_id, obligation_id, lock=True)
    if obligation.status != "planned":
        raise Conflict("Only planned obligations can be changed")
    before = snapshot(obligation)
    for name, value in changes.items():
        if name in EDITABLE:
            setattr(obligation, name, value)
    warnings = _validate(session, organization_id, obligation, confirm_not_duplicate)
    try:
        session.flush()
    except IntegrityError as exc:
        raise Conflict("The reference is already used by another obligation") from exc
    audit(session, organization_id, actor, "obligation.updated", obligation, before)
    return obligation, warnings


def next_occurrence(obligation: FinancialObligation) -> date | None:
    if obligation.recurrence == "weekly":
        following = obligation.due_date + timedelta(days=7)
    elif obligation.recurrence == "monthly":
        following = add_months(obligation.due_date, 1)
    else:
        return None
    if obligation.recurrence_end_date and following > obligation.recurrence_end_date:
        return None
    return following


def mark_paid(session: Session, organization_id: UUID, obligation_id: UUID,
              actor: Actor) -> FinancialObligation:
    """Record that the current occurrence was paid. Recurring obligations advance."""
    obligation = get(session, organization_id, obligation_id, lock=True)
    if obligation.status != "planned":
        raise Conflict("Only planned obligations can be marked paid")
    before = snapshot(obligation)
    following = next_occurrence(obligation)
    if following is None:
        obligation.status, obligation.paid_at = "paid", now()
    else:
        obligation.due_date = following
        obligation.paid_at = now()
    session.flush()
    audit(session, organization_id, actor, "obligation.paid", obligation, before)
    return obligation


def cancel(session: Session, organization_id: UUID, obligation_id: UUID, actor: Actor,
           reason: str | None) -> FinancialObligation:
    obligation = get(session, organization_id, obligation_id, lock=True)
    if obligation.status != "planned":
        raise Conflict("Only planned obligations can be cancelled")
    before = snapshot(obligation)
    obligation.status, obligation.cancelled_at = "cancelled", now()
    if reason:
        obligation.notes = ((obligation.notes or "") + f"\nCancelled: {reason}")[-1000:]
    session.flush()
    audit(session, organization_id, actor, "obligation.cancelled", obligation, before)
    return obligation
