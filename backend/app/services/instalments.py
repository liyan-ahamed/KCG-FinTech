"""Repayment schedules: deterministic generation, validation and fulfilment from allocations.

Instalment fulfilment is derived, never typed in: the sum of active allocations made to the
invoice since the agreement became active is applied to instalments in sequence order. Running
the sync again with the same allocations always gives the same result, and reversed allocations
are naturally undone.
"""

import calendar
from dataclasses import dataclass
from datetime import date, timedelta
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.models import FinancialAdjustment, InstalmentSchedule, PaymentAgreement, PaymentAllocation
from app.services.common import Actor, audit, business_today, now, snapshot

MAX_INSTALMENTS = 36
MAX_SCHEDULE_DAYS = 366
OPEN_INSTALMENT_STATUSES = ("pending", "partially_paid", "missed")


class ScheduleError(ValueError):
    pass


@dataclass(frozen=True)
class PlannedInstalment:
    due_date: date
    amount_paise: int

    def as_json(self) -> dict:
        return {"due_date": self.due_date.isoformat(), "amount_paise": self.amount_paise}


def add_months(start: date, months: int) -> date:
    month_index = start.month - 1 + months
    year, month = start.year + month_index // 12, month_index % 12 + 1
    return date(year, month, min(start.day, calendar.monthrange(year, month)[1]))


def generate_schedule(total_paise: int, count: int, first_due_date: date,
                      frequency: str) -> list[PlannedInstalment]:
    """Split integer paise into equal parts; the final instalment absorbs the remainder."""
    if count < 1 or count > MAX_INSTALMENTS:
        raise ScheduleError(f"Instalment count must be between 1 and {MAX_INSTALMENTS}")
    if total_paise < count:
        raise ScheduleError("Payable balance is too small for this many instalments")
    base, remainder = divmod(total_paise, count)
    dates = []
    for index in range(count):
        if frequency == "monthly":
            dates.append(add_months(first_due_date, index))
        elif frequency == "fortnightly":
            dates.append(first_due_date + timedelta(days=14 * index))
        elif frequency == "weekly":
            dates.append(first_due_date + timedelta(days=7 * index))
        else:
            raise ScheduleError("Unsupported instalment frequency")
    return [PlannedInstalment(due, base + (remainder if index == count - 1 else 0))
            for index, due in enumerate(dates)]


def validate_schedule(plan: list[PlannedInstalment], payable_paise: int,
                      today: date | None = None) -> list[PlannedInstalment]:
    today = today or business_today()
    if not plan:
        raise ScheduleError("Schedule must contain at least one instalment")
    if len(plan) > MAX_INSTALMENTS:
        raise ScheduleError(f"Schedule may contain at most {MAX_INSTALMENTS} instalments")
    previous = None
    for item in plan:
        if item.amount_paise <= 0:
            raise ScheduleError("Instalment amounts must be positive")
        if item.due_date < today:
            raise ScheduleError("Instalment due dates cannot be in the past")
        if item.due_date > today + timedelta(days=MAX_SCHEDULE_DAYS):
            raise ScheduleError("Schedule exceeds the maximum repayment horizon")
        if previous is not None and item.due_date <= previous:
            raise ScheduleError("Instalment due dates must be strictly increasing")
        previous = item.due_date
    total = sum(item.amount_paise for item in plan)
    if total != payable_paise:
        raise ScheduleError(f"Schedule totals {total} paise but the payable balance is "
                            f"{payable_paise} paise")
    return plan


def plan_from_json(rows: list[dict]) -> list[PlannedInstalment]:
    return [PlannedInstalment(date.fromisoformat(row["due_date"]), int(row["amount_paise"]))
            for row in rows]


def materialize(session: Session, agreement: PaymentAgreement) -> list[InstalmentSchedule]:
    """Create instalment rows once, when an agreement becomes active."""
    existing = session.scalar(select(func.count()).select_from(InstalmentSchedule)
                              .where(InstalmentSchedule.organization_id ==
                                     agreement.organization_id,
                                     InstalmentSchedule.agreement_id == agreement.id))
    if existing:
        raise ScheduleError("Schedule already exists for this agreement")
    rows = []
    for sequence, item in enumerate(plan_from_json(agreement.proposed_schedule or []), start=1):
        row = InstalmentSchedule(organization_id=agreement.organization_id,
                                 agreement_id=agreement.id, invoice_id=agreement.invoice_id,
                                 sequence=sequence, due_date=item.due_date,
                                 amount_paise=item.amount_paise, paid_paise=0, status="pending")
        session.add(row)
        rows.append(row)
    if not rows:
        raise ScheduleError("Agreement has no schedule")
    session.flush()
    return rows


def instalments_for(session: Session, agreement: PaymentAgreement) -> list[InstalmentSchedule]:
    return list(session.scalars(select(InstalmentSchedule)
                                .where(InstalmentSchedule.organization_id ==
                                       agreement.organization_id,
                                       InstalmentSchedule.agreement_id == agreement.id)
                                .order_by(InstalmentSchedule.sequence)))


def cancel_open_instalments(session: Session, agreement: PaymentAgreement) -> None:
    for row in instalments_for(session, agreement):
        if row.status in OPEN_INSTALMENT_STATUSES:
            row.status = "cancelled"
    session.flush()


def paid_since_acceptance(session: Session, agreement: PaymentAgreement) -> int:
    return int(session.scalar(select(func.coalesce(func.sum(PaymentAllocation.amount_paise), 0))
                              .where(PaymentAllocation.organization_id ==
                                     agreement.organization_id,
                                     PaymentAllocation.invoice_id == agreement.invoice_id,
                                     PaymentAllocation.status == "active",
                                     PaymentAllocation.created_at >= agreement.accepted_at)))


@dataclass
class SyncResult:
    newly_missed: list[InstalmentSchedule]
    newly_paid: list[InstalmentSchedule]
    discount_applied: FinancialAdjustment | None = None
    completed: bool = False


def sync_agreement(session: Session, agreement: PaymentAgreement,
                   today: date | None = None) -> SyncResult:
    """Recompute instalment fulfilment, apply a satisfied discount and complete when settled."""
    from app.services.allocations import outstanding_paise
    result = SyncResult([], [])
    if agreement.status != "accepted" or agreement.accepted_at is None:
        return result
    today = today or business_today()
    current = now()
    remaining = paid_since_acceptance(session, agreement)
    for row in instalments_for(session, agreement):
        if row.status == "cancelled":
            continue
        previous_status = row.status
        row.paid_paise = min(row.amount_paise, remaining)
        remaining -= row.paid_paise
        if row.paid_paise == row.amount_paise:
            row.status = "paid"
            row.paid_at = row.paid_at or current
        elif row.due_date < today:
            row.status = "missed"
            row.missed_at = row.missed_at or current
            row.paid_at = None
        else:
            row.status = "partially_paid" if row.paid_paise else "pending"
            row.paid_at = None
        if row.status != previous_status:
            if row.status == "missed":
                result.newly_missed.append(row)
            elif row.status == "paid":
                result.newly_paid.append(row)
    session.flush()

    outstanding = outstanding_paise(session, agreement.organization_id, agreement.invoice_id)
    if (agreement.kind == "early_discount" and agreement.discount_paise
            and agreement.discount_deadline and today <= agreement.discount_deadline
            and 0 < outstanding <= agreement.discount_paise):
        already = session.scalar(select(FinancialAdjustment).where(
            FinancialAdjustment.organization_id == agreement.organization_id,
            FinancialAdjustment.agreement_id == agreement.id))
        if already is None:
            # Conditions met: the required payment arrived by the deadline. The discount was
            # approved by the business approver recorded on the agreement.
            adjustment = FinancialAdjustment(
                organization_id=agreement.organization_id, invoice_id=agreement.invoice_id,
                amount_paise=-outstanding, status="approved", approved_by=agreement.approved_by,
                agreement_id=agreement.id,
                reason=f"Early payment discount under agreement {agreement.id}")
            session.add(adjustment)
            session.flush()
            audit(session, agreement.organization_id, Actor.system(),
                  "adjustment.early_discount_applied", adjustment, None)
            result.discount_applied = adjustment
            outstanding = 0
    if outstanding == 0:
        before = snapshot(agreement)
        agreement.status = "completed"
        agreement.completed_at = current
        cancel_open_instalments(session, agreement)
        session.flush()
        audit(session, agreement.organization_id, Actor.system(), "agreement.completed",
              agreement, before)
        result.completed = True
    return result


def active_agreement(session: Session, organization_id: UUID,
                     invoice_id: UUID) -> PaymentAgreement | None:
    return session.scalar(select(PaymentAgreement).where(
        PaymentAgreement.organization_id == organization_id,
        PaymentAgreement.invoice_id == invoice_id, PaymentAgreement.status == "accepted"))


def sync_invoice(session: Session, organization_id: UUID, invoice_id: UUID) -> SyncResult | None:
    agreement = active_agreement(session, organization_id, invoice_id)
    if agreement is None:
        return None
    return sync_agreement(session, agreement)
