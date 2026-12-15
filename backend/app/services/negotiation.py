"""Smart payment negotiation: proposals, counteroffers, two-party approval and activation.

Each proposal is one payment_agreements row. A counteroffer marks the earlier row `countered`
and creates a new row pointing at it, so the full negotiation chain is preserved. An agreement
becomes active (`accepted`) only when the customer has accepted it AND a business approver
(owner/admin) has approved it. Invoices are never modified: due dates and totals stay as
issued; the active schedule governs collection, and a discount becomes an approved financial
adjustment only once its conditions are satisfied.
"""

from dataclasses import dataclass, field
from datetime import UTC, date, datetime, time, timedelta
from uuid import UUID
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.dependencies import APPROVER_ROLES
from app.core.config import get_settings
from app.models import AuditLog, Invoice, PaymentAgreement
from app.services.allocations import outstanding_paise
from app.services.common import (
    Actor,
    BadRequest,
    Conflict,
    Forbidden,
    NotFound,
    audit,
    business_today,
    now,
    snapshot,
)
from app.services.instalments import (
    MAX_SCHEDULE_DAYS,
    PlannedInstalment,
    ScheduleError,
    active_agreement,
    cancel_open_instalments,
    generate_schedule,
    materialize,
    sync_agreement,
    validate_schedule,
)
from app.services.notifications import notify_event
from app.services.transitions import require_transition

DEFAULT_OFFER_DAYS = 7
CUSTOMER_KINDS = ("extension", "instalment", "commitment")
BUSINESS_KINDS = ("extension", "instalment", "commitment", "early_discount")
# Kinds that move collection onto the agreement's schedule (invoice reminders pause).
SCHEDULE_GOVERNED_KINDS = ("extension", "instalment")


@dataclass
class ProposalTerms:
    kind: str
    proposed_due_date: date | None = None
    amount_paise: int | None = None
    instalments: list[PlannedInstalment] | None = None
    instalment_count: int | None = None
    first_due_date: date | None = None
    frequency: str = "monthly"
    discount_paise: int | None = None
    discount_deadline: date | None = None
    expires_at: datetime | None = None
    note: str | None = None
    replaces_agreement_id: UUID | None = None
    extra: dict = field(default_factory=dict)


def _transition(agreement: PaymentAgreement, target: str) -> None:
    try:
        require_transition("agreement", agreement.status, target)
    except ValueError as exc:
        raise Conflict(str(exc)) from exc
    agreement.status = target


def _party(actor: Actor) -> str:
    return "customer" if actor.kind == "customer" else "business"


def _is_approver(actor: Actor) -> bool:
    return actor.kind == "staff" and actor.role in APPROVER_ROLES


def _end_of_business_day(day: date) -> datetime:
    zone = ZoneInfo(get_settings().business_timezone)
    return datetime.combine(day, time(23, 59, 59), zone).astimezone(UTC)


def get_agreement(session: Session, organization_id: UUID, agreement_id: UUID, *,
                  customer_id: UUID | None = None, scope_invoice_id: UUID | None = None,
                  for_update: bool = False) -> PaymentAgreement:
    statement = select(PaymentAgreement).where(PaymentAgreement.organization_id ==
                                               organization_id,
                                               PaymentAgreement.id == agreement_id)
    if customer_id is not None:
        statement = statement.join(Invoice, (Invoice.organization_id ==
                                             PaymentAgreement.organization_id)
                                   & (Invoice.id == PaymentAgreement.invoice_id)) \
            .where(Invoice.customer_id == customer_id)
    if scope_invoice_id is not None:
        statement = statement.where(PaymentAgreement.invoice_id == scope_invoice_id)
    if for_update:
        statement = statement.with_for_update(of=PaymentAgreement)
    agreement = session.scalar(statement)
    if agreement is None:
        raise NotFound("Agreement not found")
    return agreement


def _lock_invoice(session: Session, organization_id: UUID, invoice_id: UUID) -> Invoice:
    invoice = session.scalar(select(Invoice).where(Invoice.organization_id == organization_id,
                                                   Invoice.id == invoice_id,
                                                   Invoice.kind == "receivable")
                             .with_for_update())
    if invoice is None:
        raise NotFound("Invoice not found")
    return invoice


def _build_schedule(invoice: Invoice, terms: ProposalTerms, payable: int,
                    today: date) -> tuple[list[PlannedInstalment], dict]:
    """Validate kind-specific terms and return (schedule, extra column values)."""
    horizon = today + timedelta(days=MAX_SCHEDULE_DAYS)
    try:
        if terms.kind == "extension":
            due = terms.proposed_due_date
            if due is None:
                raise BadRequest("proposed_due_date is required for an extension")
            if invoice.due_date is not None and due <= invoice.due_date:
                raise BadRequest("Extension date must be after the current invoice due date")
            if due < today or due > horizon:
                raise BadRequest("Extension date is outside the allowed range")
            return validate_schedule([PlannedInstalment(due, payable)], payable, today), {}
        if terms.kind == "instalment":
            if terms.instalments:
                plan = terms.instalments
            elif terms.instalment_count and terms.first_due_date:
                plan = generate_schedule(payable, terms.instalment_count, terms.first_due_date,
                                         terms.frequency)
            else:
                raise BadRequest("Provide instalments or instalment_count with first_due_date")
            if len(plan) < 2:
                raise BadRequest("An instalment plan needs at least two instalments")
            return validate_schedule(plan, payable, today), {}
        if terms.kind == "commitment":
            due, amount = terms.proposed_due_date, terms.amount_paise or payable
            if due is None:
                raise BadRequest("proposed_due_date is required for a payment commitment")
            if amount > payable:
                raise BadRequest("Committed amount exceeds the outstanding balance")
            return validate_schedule([PlannedInstalment(due, amount)], amount, today), \
                {"amount_paise": amount}
        if terms.kind == "early_discount":
            discount, deadline = terms.discount_paise, terms.discount_deadline
            if not discount or deadline is None:
                raise BadRequest("discount_paise and discount_deadline are required")
            if discount >= payable:
                raise BadRequest("Discount must be smaller than the outstanding balance")
            if deadline < today:
                raise BadRequest("Discount deadline cannot be in the past")
            if invoice.due_date is not None and deadline > invoice.due_date:
                raise BadRequest("Early payment discount deadline must not be after the due date")
            required = payable - discount
            eligibility = {"required_payment_paise": required, "pay_by": deadline.isoformat(),
                           "settles_invoice_in_full": True, "accepted_before_expiry": True,
                           "applies_to_payments_allocated_after_acceptance": True}
            return validate_schedule([PlannedInstalment(deadline, required)], required, today), \
                {"discount_paise": discount, "discount_deadline": deadline,
                 "eligibility": eligibility}
    except ScheduleError as exc:
        raise BadRequest(str(exc)) from exc
    raise BadRequest("Unsupported agreement kind")


def _new_proposal(session: Session, invoice: Invoice, actor: Actor, terms: ProposalTerms,
                  previous: PaymentAgreement | None) -> PaymentAgreement:
    party = _party(actor)
    allowed = CUSTOMER_KINDS if party == "customer" else BUSINESS_KINDS
    if terms.kind not in allowed:
        raise Forbidden("This party cannot propose that kind of agreement")
    if invoice.status != "issued":
        raise Conflict("Agreements can only be negotiated for issued invoices")
    payable = outstanding_paise(session, invoice.organization_id, invoice.id)
    if payable <= 0:
        raise Conflict("Invoice has no outstanding balance")
    open_proposal = session.scalar(select(PaymentAgreement.id).where(
        PaymentAgreement.organization_id == invoice.organization_id,
        PaymentAgreement.invoice_id == invoice.id, PaymentAgreement.status == "proposed"))
    if open_proposal is not None:
        raise Conflict("An open proposal already exists for this invoice; respond to or "
                       "counter it")
    active = active_agreement(session, invoice.organization_id, invoice.id)
    replaces = terms.replaces_agreement_id
    if active is not None and replaces != active.id:
        raise Conflict("An active agreement exists; propose a replacement for it instead")
    if active is None and replaces is not None:
        raise Conflict("The agreement to replace is no longer active")
    today = business_today()
    schedule, extra = _build_schedule(invoice, terms, payable, today)
    current = now()
    expires_at = terms.expires_at or current + timedelta(days=DEFAULT_OFFER_DAYS)
    if expires_at.tzinfo is None:
        raise BadRequest("expires_at must include a timezone")
    if expires_at <= current:
        raise BadRequest("Offer expiry must be in the future")
    if terms.kind == "early_discount" and expires_at > _end_of_business_day(
            terms.discount_deadline):
        raise BadRequest("Discount offer must expire no later than the discount deadline")
    agreement = PaymentAgreement(
        organization_id=invoice.organization_id, invoice_id=invoice.id, status="proposed",
        kind=terms.kind, proposed_by_type=party, proposed_by_user_id=actor.user_id,
        previous_agreement_id=previous.id if previous else None,
        replaces_agreement_id=replaces, payable_paise=payable,
        proposed_due_date=schedule[-1].due_date,
        proposed_schedule=[item.as_json() for item in schedule], expires_at=expires_at,
        note=terms.note, customer_decision="pending", business_decision="pending", **extra)
    if party == "customer":
        agreement.customer_decision, agreement.customer_decided_at = "accepted", current
    elif _is_approver(actor):
        agreement.business_decision, agreement.business_decided_at = "accepted", current
        agreement.approved_by = actor.user_id
    session.add(agreement)
    session.flush()
    audit(session, invoice.organization_id, actor,
          "agreement.countered" if previous else "agreement.proposed", agreement, None)
    _notify(session, agreement, invoice, actor, f"New {terms.kind.replace('_', ' ')} proposal "
            f"for invoice {invoice.number}")
    return agreement


def _notify(session: Session, agreement: PaymentAgreement, invoice: Invoice, actor: Actor,
            title: str) -> None:
    body = (f"Agreement {agreement.id} is {agreement.status}. Payable balance "
            f"{agreement.payable_paise} paise.")
    if actor.kind == "customer":
        notify_event(session, agreement.organization_id, category="negotiation_update",
                     title=title, body=body, entity_type="payment_agreement",
                     entity_id=agreement.id, organization_wide=True)
    else:
        notify_event(session, agreement.organization_id, category="negotiation_update",
                     title=title, body=body, entity_type="payment_agreement",
                     entity_id=agreement.id, customer_id=invoice.customer_id)


def propose(session: Session, organization_id: UUID, invoice_id: UUID, actor: Actor,
            terms: ProposalTerms) -> PaymentAgreement:
    invoice = _lock_invoice(session, organization_id, invoice_id)
    return _new_proposal(session, invoice, actor, terms, previous=None)


def _expire_if_needed(session: Session, agreement: PaymentAgreement) -> bool:
    if agreement.status == "proposed" and agreement.expires_at and agreement.expires_at <= now():
        before = snapshot(agreement)
        _transition(agreement, "expired")
        session.flush()
        audit(session, agreement.organization_id, Actor.system(), "agreement.expired",
              agreement, before)
        return True
    return False


def _require_pending_for(agreement: PaymentAgreement, actor: Actor) -> None:
    if agreement.status != "proposed":
        raise Conflict(f"Agreement is {agreement.status}")
    decision = agreement.customer_decision if _party(actor) == "customer" \
        else agreement.business_decision
    if decision != "pending":
        raise Conflict("This party has already responded to the proposal")


def counter(session: Session, organization_id: UUID, agreement_id: UUID, actor: Actor,
            terms: ProposalTerms, *, customer_id: UUID | None = None,
            scope_invoice_id: UUID | None = None) -> PaymentAgreement:
    agreement = get_agreement(session, organization_id, agreement_id, customer_id=customer_id,
                              scope_invoice_id=scope_invoice_id)
    invoice = _lock_invoice(session, organization_id, agreement.invoice_id)
    session.refresh(agreement, with_for_update=True)
    if _expire_if_needed(session, agreement):
        raise Conflict("Proposal has expired")
    _require_pending_for(agreement, actor)
    before = snapshot(agreement)
    _transition(agreement, "countered")
    if _party(actor) == "customer":
        agreement.customer_decision, agreement.customer_decided_at = "rejected", now()
    else:
        agreement.business_decision, agreement.business_decided_at = "rejected", now()
    agreement.decision_reason = "Countered"
    session.flush()
    audit(session, organization_id, actor, "agreement.superseded", agreement, before)
    terms.replaces_agreement_id = agreement.replaces_agreement_id
    return _new_proposal(session, invoice, actor, terms, previous=agreement)


def _activate_if_ready(session: Session, agreement: PaymentAgreement, invoice: Invoice,
                       actor: Actor) -> None:
    if agreement.customer_decision != "accepted" or agreement.business_decision != "accepted":
        return
    payable = outstanding_paise(session, invoice.organization_id, invoice.id)
    if agreement.kind == "commitment":
        stale = (agreement.amount_paise or 0) > payable
    else:
        stale = payable != agreement.payable_paise
    if stale or invoice.status != "issued":
        raise Conflict("The invoice balance changed since this proposal; submit a counteroffer")
    from app.services.payment_links import cancel_active_links
    if agreement.replaces_agreement_id is not None:
        old = session.scalar(select(PaymentAgreement).where(
            PaymentAgreement.organization_id == agreement.organization_id,
            PaymentAgreement.id == agreement.replaces_agreement_id).with_for_update())
        if old is None or old.status != "accepted":
            raise Conflict("The agreement being replaced is no longer active")
        old_before = snapshot(old)
        _transition(old, "replaced")
        old.cancelled_at, old.cancel_reason = now(), f"Replaced by agreement {agreement.id}"
        cancel_open_instalments(session, old)
        session.flush()
        audit(session, old.organization_id, actor, "agreement.replaced", old, old_before)
    elif active_agreement(session, invoice.organization_id, invoice.id) is not None:
        raise Conflict("Another agreement is already active for this invoice")
    # Any collectable link for the old terms would allow duplicate collection.
    cancel_active_links(session, invoice.organization_id, invoice.id, actor)
    before = snapshot(agreement)
    _transition(agreement, "accepted")
    agreement.accepted_at = now()
    session.flush()
    try:
        materialize(session, agreement)
    except ScheduleError as exc:
        raise Conflict(str(exc)) from exc
    audit(session, agreement.organization_id, actor, "agreement.activated", agreement, before)
    sync_agreement(session, agreement)


def customer_accept(session: Session, organization_id: UUID, agreement_id: UUID,
                    actor: Actor, *, customer_id: UUID,
                    scope_invoice_id: UUID | None) -> PaymentAgreement:
    agreement = get_agreement(session, organization_id, agreement_id, customer_id=customer_id,
                              scope_invoice_id=scope_invoice_id)
    invoice = _lock_invoice(session, organization_id, agreement.invoice_id)
    session.refresh(agreement, with_for_update=True)
    if _expire_if_needed(session, agreement):
        raise Conflict("Proposal has expired")
    _require_pending_for(agreement, actor)
    before = snapshot(agreement)
    agreement.customer_decision, agreement.customer_decided_at = "accepted", now()
    session.flush()
    audit(session, organization_id, actor, "agreement.customer_accepted", agreement, before)
    _activate_if_ready(session, agreement, invoice, actor)
    _notify(session, agreement, invoice, actor, f"Customer accepted proposal for invoice "
            f"{invoice.number}")
    return agreement


def business_approve(session: Session, organization_id: UUID, agreement_id: UUID,
                     actor: Actor) -> PaymentAgreement:
    if not _is_approver(actor):
        raise Forbidden("Only an owner or admin can approve payment agreements")
    agreement = get_agreement(session, organization_id, agreement_id)
    invoice = _lock_invoice(session, organization_id, agreement.invoice_id)
    session.refresh(agreement, with_for_update=True)
    if _expire_if_needed(session, agreement):
        raise Conflict("Proposal has expired")
    _require_pending_for(agreement, actor)
    before = snapshot(agreement)
    agreement.business_decision, agreement.business_decided_at = "accepted", now()
    agreement.approved_by = actor.user_id
    session.flush()
    audit(session, organization_id, actor, "agreement.business_approved", agreement, before)
    _activate_if_ready(session, agreement, invoice, actor)
    _notify(session, agreement, invoice, actor, f"Proposal approved for invoice {invoice.number}")
    return agreement


def reject(session: Session, organization_id: UUID, agreement_id: UUID, actor: Actor,
           reason: str, *, customer_id: UUID | None = None,
           scope_invoice_id: UUID | None = None) -> PaymentAgreement:
    if actor.kind == "staff" and not _is_approver(actor):
        raise Forbidden("Only an owner or admin can reject payment agreements")
    agreement = get_agreement(session, organization_id, agreement_id, customer_id=customer_id,
                              scope_invoice_id=scope_invoice_id)
    # Lock order everywhere: invoice, then agreement.
    invoice = _lock_invoice(session, organization_id, agreement.invoice_id)
    session.refresh(agreement, with_for_update=True)
    if _expire_if_needed(session, agreement):
        raise Conflict("Proposal has expired")
    _require_pending_for(agreement, actor)
    before = snapshot(agreement)
    _transition(agreement, "rejected")
    if _party(actor) == "customer":
        agreement.customer_decision, agreement.customer_decided_at = "rejected", now()
    else:
        agreement.business_decision, agreement.business_decided_at = "rejected", now()
    agreement.decision_reason = reason
    session.flush()
    audit(session, organization_id, actor, "agreement.rejected", agreement, before)
    _notify(session, agreement, invoice, actor, f"Proposal rejected for invoice {invoice.number}")
    return agreement


def cancel(session: Session, organization_id: UUID, agreement_id: UUID, actor: Actor,
           reason: str, *, customer_id: UUID | None = None,
           scope_invoice_id: UUID | None = None) -> PaymentAgreement:
    """Withdraw a proposal (its proposer or an approver) or end an active agreement (approver)."""
    agreement = get_agreement(session, organization_id, agreement_id, customer_id=customer_id,
                              scope_invoice_id=scope_invoice_id)
    invoice = _lock_invoice(session, organization_id, agreement.invoice_id)
    session.refresh(agreement, with_for_update=True)
    if agreement.status == "proposed":
        if not (_is_approver(actor) or agreement.proposed_by_type == _party(actor)):
            raise Forbidden("Only the proposer or an approver can withdraw this proposal")
    elif agreement.status == "accepted" and not _is_approver(actor):
        raise Forbidden("Only an owner or admin can cancel an active agreement; customers "
                        "may propose a replacement")
    before = snapshot(agreement)
    _transition(agreement, "cancelled")
    agreement.cancelled_at, agreement.cancelled_by = now(), actor.user_id
    agreement.cancel_reason = reason
    if before["status"] == "accepted":
        from app.services.payment_links import cancel_active_links
        cancel_active_links(session, organization_id, agreement.invoice_id, actor,
                            instalment_only=True)
        cancel_open_instalments(session, agreement)
    session.flush()
    audit(session, organization_id, actor, "agreement.cancelled", agreement, before)
    _notify(session, agreement, invoice, actor, f"Agreement cancelled for invoice "
            f"{invoice.number}")
    return agreement


def negotiation_chain(session: Session, agreement: PaymentAgreement) -> list[PaymentAgreement]:
    """All proposals for the invoice, oldest first, so every earlier offer stays visible."""
    return list(session.scalars(select(PaymentAgreement).where(
        PaymentAgreement.organization_id == agreement.organization_id,
        PaymentAgreement.invoice_id == agreement.invoice_id)
        .order_by(PaymentAgreement.created_at, PaymentAgreement.id)))


def agreement_audit_trail(session: Session, organization_id: UUID,
                          agreement_ids: list[UUID]) -> list[AuditLog]:
    return list(session.scalars(select(AuditLog).where(
        AuditLog.organization_id == organization_id,
        AuditLog.entity_type == "payment_agreements",
        AuditLog.entity_id.in_(agreement_ids)).order_by(AuditLog.created_at)))
