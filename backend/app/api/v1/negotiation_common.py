"""Shared helpers between staff and portal negotiation endpoints."""

from sqlalchemy.orm import Session

from app.models import PaymentAgreement
from app.schemas.resolution import ProposalCreate
from app.services.instalments import PlannedInstalment, instalments_for
from app.services.negotiation import ProposalTerms, agreement_audit_trail, negotiation_chain


def terms_from(body: ProposalCreate) -> ProposalTerms:
    return ProposalTerms(
        kind=body.kind, proposed_due_date=body.proposed_due_date, amount_paise=body.amount_paise,
        instalments=[PlannedInstalment(i.due_date, i.amount_paise) for i in body.instalments]
        if body.instalments else None,
        instalment_count=body.instalment_count, first_due_date=body.first_due_date,
        frequency=body.frequency, discount_paise=body.discount_paise,
        discount_deadline=body.discount_deadline, expires_at=body.expires_at, note=body.note,
        replaces_agreement_id=body.replaces_agreement_id)


def agreement_detail(session: Session, agreement: PaymentAgreement) -> dict:
    chain = negotiation_chain(session, agreement)
    events = [{"at": entry.created_at, "action": entry.action, "agreement_id": entry.entity_id,
               "actor_type": (entry.after or {}).get("_actor", {}).get("type", "unknown"),
               "status": (entry.after or {}).get("status")}
              for entry in agreement_audit_trail(session, agreement.organization_id,
                                                 [item.id for item in chain])]
    return {"agreement": agreement, "instalments": instalments_for(session, agreement),
            "history": chain, "events": events}
