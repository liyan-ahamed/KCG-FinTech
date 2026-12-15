"""Scheduled reminder scans. Safe to run repeatedly: every reminder has a stable dedupe key.

Rules
- Invoice reminders (upcoming, overdue stages) skip invoices whose collection is governed by an
  active extension or instalment agreement, and overdue reminders pause while a dispute other
  than an expected-payment-date notice is active.
- Instalment reminders: upcoming within N days; missed once the due date has passed unpaid.
  A missed commitment raises `commitment_missed`; a missed early-discount deadline ends the
  discount agreement (the conditions were not met) and the invoice reverts to its own terms.
- Proposals nearing expiry warn the party who still has to respond; expired ones are closed.
"""

from dataclasses import dataclass, field
from datetime import date, timedelta

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import get_settings
from app.models import Dispute, InstalmentSchedule, Invoice, PaymentAgreement
from app.services.allocations import outstanding_paise
from app.services.common import Actor, audit, business_today, now, snapshot
from app.services.disputes import ACTIVE_STATUSES
from app.services.instalments import cancel_open_instalments, sync_agreement
from app.services.negotiation import SCHEDULE_GOVERNED_KINDS
from app.services.notifications import notify


@dataclass
class ReminderReport:
    created: int = 0
    expired_offers: int = 0
    missed_instalments: int = 0
    details: list[str] = field(default_factory=list)


def _governed_invoice_ids(session: Session) -> set:
    return set(session.scalars(select(PaymentAgreement.invoice_id).where(
        PaymentAgreement.status == "accepted",
        PaymentAgreement.kind.in_(SCHEDULE_GOVERNED_KINDS))))


def _disputed_invoice_ids(session: Session) -> set:
    return set(session.scalars(select(Dispute.invoice_id).where(
        Dispute.status.in_(ACTIVE_STATUSES), Dispute.category != "expected_payment_date")))


def invoice_reminders(session: Session, today: date, report: ReminderReport) -> None:
    settings = get_settings()
    governed, disputed = _governed_invoice_ids(session), _disputed_invoice_ids(session)
    horizon = today + timedelta(days=settings.reminder_upcoming_days)
    first_stage = min(settings.reminder_overdue_stages)
    invoices = session.scalars(select(Invoice).where(
        Invoice.status == "issued", Invoice.kind == "receivable", Invoice.due_date.is_not(None),
        Invoice.due_date <= horizon)).all()
    for invoice in invoices:
        if invoice.id in governed:
            continue
        days_overdue = (today - invoice.due_date).days
        if days_overdue < first_stage and invoice.due_date < today:
            continue
        balance = outstanding_paise(session, invoice.organization_id, invoice.id)
        if balance <= 0:
            continue
        if invoice.due_date >= today:
            created = notify(
                session, invoice.organization_id, recipient_type="customer",
                customer_id=invoice.customer_id, category="invoice_upcoming",
                title=f"Invoice {invoice.number} is due on {invoice.due_date.isoformat()}",
                body=f"Outstanding balance: {balance} paise.", entity_type="invoice",
                entity_id=invoice.id,
                dedupe_key=f"invoice_upcoming:{invoice.id}:{invoice.due_date.isoformat()}")
            report.created += int(created)
            continue
        if invoice.id in disputed:
            continue
        stage = max(s for s in settings.reminder_overdue_stages if days_overdue >= s)
        for recipient in ("customer", "organization"):
            created = notify(
                session, invoice.organization_id, recipient_type=recipient,
                customer_id=invoice.customer_id if recipient == "customer" else None,
                category="invoice_overdue",
                title=f"Invoice {invoice.number} is {days_overdue} days overdue",
                body=f"Outstanding balance: {balance} paise.", entity_type="invoice",
                entity_id=invoice.id,
                dedupe_key=f"invoice_overdue:{invoice.id}:{invoice.due_date.isoformat()}:"
                           f"{stage}:{recipient}")
            report.created += int(created)


def instalment_reminders(session: Session, today: date, report: ReminderReport) -> None:
    settings = get_settings()
    horizon = today + timedelta(days=settings.reminder_upcoming_days)
    agreements = session.scalars(select(PaymentAgreement).where(
        PaymentAgreement.status == "accepted")).all()
    for agreement in agreements:
        # Same lock order as payments and negotiation (invoice, then agreement). An invoice
        # busy with a payment is skipped and picked up by the next idempotent run.
        invoice = session.scalar(select(Invoice).where(
            Invoice.organization_id == agreement.organization_id,
            Invoice.id == agreement.invoice_id).with_for_update(skip_locked=True))
        if invoice is None:
            continue
        session.refresh(agreement, with_for_update=True)
        if agreement.status != "accepted":
            continue
        result = sync_agreement(session, agreement, today)
        if result.completed:
            continue
        report.missed_instalments += len(result.newly_missed)
        rows = session.scalars(select(InstalmentSchedule).where(
            InstalmentSchedule.organization_id == agreement.organization_id,
            InstalmentSchedule.agreement_id == agreement.id)
            .order_by(InstalmentSchedule.sequence)).all()
        discount_missed = False
        for row in rows:
            remaining = row.amount_paise - row.paid_paise
            if row.status in ("pending", "partially_paid") and today <= row.due_date <= horizon:
                created = notify(
                    session, agreement.organization_id, recipient_type="customer",
                    customer_id=invoice.customer_id, category="instalment_upcoming",
                    title=f"Payment of {remaining} paise due {row.due_date.isoformat()}",
                    body=f"Instalment {row.sequence} for invoice {invoice.number}.",
                    entity_type="instalment", entity_id=row.id,
                    dedupe_key=f"instalment_upcoming:{row.id}:{row.due_date.isoformat()}")
                report.created += int(created)
            if row.status == "missed":
                if agreement.kind == "early_discount":
                    discount_missed = True
                category = "commitment_missed" if agreement.kind == "commitment" \
                    else "instalment_missed"
                for recipient in ("customer", "organization"):
                    created = notify(
                        session, agreement.organization_id, recipient_type=recipient,
                        customer_id=invoice.customer_id if recipient == "customer" else None,
                        category=category,
                        title=f"Missed payment for invoice {invoice.number}",
                        body=f"{remaining} paise was due on {row.due_date.isoformat()} "
                             f"(instalment {row.sequence}).",
                        entity_type="instalment", entity_id=row.id,
                        dedupe_key=f"{category}:{row.id}:{recipient}")
                    report.created += int(created)
        if discount_missed:
            before = snapshot(agreement)
            agreement.status = "cancelled"
            agreement.cancelled_at = now()
            agreement.cancel_reason = "Early payment discount conditions were not met by the " \
                                      "deadline"
            cancel_open_instalments(session, agreement)
            session.flush()
            audit(session, agreement.organization_id, Actor.system(),
                  "agreement.discount_lapsed", agreement, before)


def offer_reminders(session: Session, report: ReminderReport) -> None:
    current = now()
    warning = current + timedelta(hours=get_settings().offer_expiry_warning_hours)
    proposals = session.scalars(select(PaymentAgreement).where(
        PaymentAgreement.status == "proposed", PaymentAgreement.expires_at.is_not(None),
        PaymentAgreement.expires_at <= warning).with_for_update(skip_locked=True)).all()
    for agreement in proposals:
        invoice = session.scalar(select(Invoice).where(
            Invoice.organization_id == agreement.organization_id,
            Invoice.id == agreement.invoice_id))
        if agreement.expires_at <= current:
            before = snapshot(agreement)
            agreement.status = "expired"
            session.flush()
            audit(session, agreement.organization_id, Actor.system(), "agreement.expired",
                  agreement, before)
            report.expired_offers += 1
            continue
        targets = []
        if agreement.customer_decision == "pending":
            targets.append("customer")
        if agreement.business_decision == "pending":
            targets.append("organization")
        for recipient in targets:
            created = notify(
                session, agreement.organization_id, recipient_type=recipient,
                customer_id=invoice.customer_id if recipient == "customer" else None,
                category="offer_expiring",
                title=f"Payment offer for invoice {invoice.number} expires soon",
                body=f"Respond before {agreement.expires_at.isoformat()}.",
                entity_type="payment_agreement", entity_id=agreement.id,
                dedupe_key=f"offer_expiring:{agreement.id}:{recipient}")
            report.created += int(created)


def run_all(session: Session, today: date | None = None) -> ReminderReport:
    today = today or business_today()
    report = ReminderReport()
    offer_reminders(session, report)
    instalment_reminders(session, today, report)
    invoice_reminders(session, today, report)
    session.flush()
    return report
