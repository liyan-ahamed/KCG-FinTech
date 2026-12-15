"""Payment Resolution Centre: disputes, messages, document requests and resolution.

Disputes never touch invoice balances. Any credit or correction agreed while resolving a
dispute must go through the financial adjustment approval workflow.
"""

from datetime import date
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import (
    Dispute,
    DisputeMessage,
    DocumentRequest,
    FinancialDocument,
    Invoice,
    Membership,
    User,
)
from app.services.common import (
    Actor,
    BadRequest,
    Conflict,
    NotFound,
    audit,
    business_today,
    now,
    snapshot,
)
from app.services.documents import DocumentLinks, store_document
from app.services.notifications import notify_event
from app.services.transitions import require_transition

ACTIVE_STATUSES = ("open", "reviewing", "awaiting_customer")
CLOSED_STATUSES = ("resolved", "rejected")
DEFAULT_PRIORITY = {"approval_delay": "low", "expected_payment_date": "low",
                    "incorrect_amount": "high", "incomplete_delivery": "high"}
CATEGORY_LABELS = {
    "general": "Invoice dispute", "incorrect_amount": "Incorrect invoice amount",
    "incomplete_delivery": "Incomplete delivery", "quality_issue": "Quality or service issue",
    "missing_documents": "Missing purchase order or delivery documents",
    "approval_delay": "Internal approval delay", "expected_payment_date": "Expected payment date",
}


def _transition(dispute: Dispute, target: str) -> None:
    try:
        require_transition("dispute", dispute.status, target)
    except ValueError as exc:
        raise Conflict(str(exc)) from exc
    dispute.status = target


def get_dispute(session: Session, organization_id: UUID, dispute_id: UUID, *,
                customer_id: UUID | None = None, scope_invoice_id: UUID | None = None,
                for_update: bool = False) -> Dispute:
    statement = select(Dispute).where(Dispute.organization_id == organization_id,
                                      Dispute.id == dispute_id)
    if customer_id is not None:
        statement = statement.where(Dispute.customer_id == customer_id)
    if scope_invoice_id is not None:
        statement = statement.where(Dispute.invoice_id == scope_invoice_id)
    if for_update:
        statement = statement.with_for_update()
    dispute = session.scalar(statement)
    if dispute is None:
        raise NotFound("Resolution request not found")
    return dispute


def _message(session: Session, dispute: Dispute, sender_type: str, body: str,
             author_user_id: UUID | None = None, document_id: UUID | None = None
             ) -> DisputeMessage:
    message = DisputeMessage(organization_id=dispute.organization_id, dispute_id=dispute.id,
                             sender_type=sender_type, body=body, author_user_id=author_user_id,
                             document_id=document_id)
    session.add(message)
    dispute.last_activity_at = now()
    session.flush()
    return message


def _notify_counterparty(session: Session, dispute: Dispute, actor: Actor, title: str,
                         body: str) -> None:
    if actor.kind == "customer":
        notify_event(session, dispute.organization_id, category="dispute_update", title=title,
                     body=body, entity_type="dispute", entity_id=dispute.id,
                     user_id=dispute.assigned_to, organization_wide=dispute.assigned_to is None)
    else:
        notify_event(session, dispute.organization_id, category="dispute_update", title=title,
                     body=body, entity_type="dispute", entity_id=dispute.id,
                     customer_id=dispute.customer_id)


def create_dispute(session: Session, invoice: Invoice, actor: Actor, *, category: str,
                   reason: str, disputed_amount_paise: int | None,
                   expected_payment_date: date | None) -> Dispute:
    if invoice.status != "issued" or invoice.kind != "receivable":
        raise Conflict("Resolution requests can only be raised for issued invoices")
    if disputed_amount_paise is not None and disputed_amount_paise > invoice.total_paise:
        raise BadRequest("Disputed amount cannot exceed the invoice total")
    if category == "incorrect_amount" and disputed_amount_paise is None:
        raise BadRequest("Report the disputed amount for an incorrect invoice amount")
    if category == "expected_payment_date" and expected_payment_date is None:
        raise BadRequest("Provide the expected payment date")
    if expected_payment_date is not None and expected_payment_date < business_today():
        raise BadRequest("Expected payment date cannot be in the past")
    duplicate = session.scalar(select(Dispute.id).where(
        Dispute.organization_id == invoice.organization_id, Dispute.invoice_id == invoice.id,
        Dispute.category == category, Dispute.status.in_(ACTIVE_STATUSES)))
    if duplicate is not None:
        raise Conflict("An active resolution request of this type already exists for the invoice")
    dispute = Dispute(organization_id=invoice.organization_id, invoice_id=invoice.id,
                      customer_id=invoice.customer_id, status="open", reason=reason,
                      category=category, priority=DEFAULT_PRIORITY.get(category, "medium"),
                      raised_by_type="customer" if actor.kind == "customer" else "staff",
                      disputed_amount_paise=disputed_amount_paise,
                      expected_payment_date=expected_payment_date, last_activity_at=now())
    session.add(dispute)
    session.flush()
    sender = "customer" if actor.kind == "customer" else "staff"
    _message(session, dispute, sender, reason, author_user_id=actor.user_id)
    _message(session, dispute, "system",
             f"{CATEGORY_LABELS[category]} raised for invoice {invoice.number}. "
             "The invoice balance is unchanged while this request is reviewed.")
    audit(session, dispute.organization_id, actor, "dispute.created", dispute, None)
    _notify_counterparty(session, dispute, actor, f"New resolution request: {invoice.number}",
                         f"{CATEGORY_LABELS[category]}: {reason[:300]}")
    return dispute


def add_message(session: Session, dispute: Dispute, actor: Actor, body: str,
                document_id: UUID | None = None) -> DisputeMessage:
    if dispute.status in CLOSED_STATUSES:
        raise Conflict("Resolution request is closed")
    before = snapshot(dispute)
    if actor.kind == "customer" and dispute.status == "awaiting_customer":
        _transition(dispute, "reviewing")
    message = _message(session, dispute, "customer" if actor.kind == "customer" else "staff",
                       body, author_user_id=actor.user_id, document_id=document_id)
    audit(session, dispute.organization_id, actor, "dispute.message_added", dispute, before)
    _notify_counterparty(session, dispute, actor, "New message on your resolution request"
                         if actor.kind != "customer" else "Customer replied", body[:300])
    return message


def assign(session: Session, dispute: Dispute, actor: Actor, assigned_to: UUID | None,
           priority: str | None) -> Dispute:
    if dispute.status in CLOSED_STATUSES:
        raise Conflict("Resolution request is closed")
    before = snapshot(dispute)
    notes = []
    if assigned_to is not None:
        member = session.execute(select(User.full_name).join(Membership,
                                 Membership.user_id == User.id)
                                 .where(Membership.organization_id == dispute.organization_id,
                                        Membership.user_id == assigned_to,
                                        User.is_active.is_(True))).first()
        if member is None:
            raise BadRequest("Assignee must be an active member of the organization")
        dispute.assigned_to = assigned_to
        dispute.assigned_at = now()
        notes.append(f"Assigned to {member.full_name}")
        if dispute.status == "open":
            _transition(dispute, "reviewing")
    if priority is not None and priority != dispute.priority:
        notes.append(f"Priority changed from {dispute.priority} to {priority}")
        dispute.priority = priority
    if not notes:
        raise BadRequest("Provide an assignee or a priority")
    _message(session, dispute, "system", "; ".join(notes), author_user_id=actor.user_id)
    audit(session, dispute.organization_id, actor, "dispute.assigned", dispute, before)
    if assigned_to is not None and assigned_to != actor.user_id:
        notify_event(session, dispute.organization_id, category="dispute_update",
                     title="Resolution request assigned to you", body=dispute.reason[:300],
                     entity_type="dispute", entity_id=dispute.id, user_id=assigned_to)
    return dispute


def start_review(session: Session, dispute: Dispute, actor: Actor) -> Dispute:
    before = snapshot(dispute)
    _transition(dispute, "reviewing")
    _message(session, dispute, "system", "Review started", author_user_id=actor.user_id)
    audit(session, dispute.organization_id, actor, "dispute.review_started", dispute, before)
    return dispute


def request_information(session: Session, dispute: Dispute, actor: Actor,
                        body: str) -> DisputeMessage:
    before = snapshot(dispute)
    _transition(dispute, "awaiting_customer")
    message = _message(session, dispute, "staff", body, author_user_id=actor.user_id)
    audit(session, dispute.organization_id, actor, "dispute.information_requested", dispute,
          before)
    _notify_counterparty(session, dispute, actor, "More information requested", body[:300])
    return message


def create_document_request(session: Session, dispute: Dispute, actor: Actor, description: str,
                            due_date: date | None) -> DocumentRequest:
    if dispute.status in CLOSED_STATUSES:
        raise Conflict("Resolution request is closed")
    if due_date is not None and due_date < business_today():
        raise BadRequest("Due date cannot be in the past")
    before = snapshot(dispute)
    direction = "to_business" if actor.kind == "customer" else "to_customer"
    request = DocumentRequest(organization_id=dispute.organization_id, dispute_id=dispute.id,
                              description=description, status="open", direction=direction,
                              requested_by=actor.user_id, due_date=due_date)
    session.add(request)
    if direction == "to_customer" and dispute.status != "awaiting_customer":
        _transition(dispute, "awaiting_customer")
    session.flush()
    who = "Customer requested" if direction == "to_business" else "Document requested"
    _message(session, dispute, "system", f"{who}: {description}", author_user_id=actor.user_id)
    audit(session, dispute.organization_id, actor, "document_request.created", request, None)
    audit(session, dispute.organization_id, actor, "dispute.document_requested", dispute, before)
    _notify_counterparty(session, dispute, actor, "Document requested", description)
    return request


def upload_document(session: Session, dispute: Dispute, actor: Actor, *, filename: str,
                    content_type: str, content: bytes, note: str | None,
                    document_request_id: UUID | None, document_type: str = "dispute_evidence",
                    max_bytes: int | None = None) -> tuple[FinancialDocument, DisputeMessage]:
    if dispute.status in CLOSED_STATUSES:
        raise Conflict("Resolution request is closed")
    request = None
    if document_request_id is not None:
        request = session.scalar(select(DocumentRequest).where(
            DocumentRequest.organization_id == dispute.organization_id,
            DocumentRequest.dispute_id == dispute.id,
            DocumentRequest.id == document_request_id).with_for_update())
        if request is None:
            raise NotFound("Document request not found")
        expected = "to_customer" if actor.kind == "customer" else "to_business"
        if request.direction != expected:
            raise Conflict("This document request is addressed to the other party")
        if request.status not in ("open", "rejected"):
            raise Conflict("Document request is not awaiting a document")
    before = snapshot(dispute)
    document = store_document(session, dispute.organization_id, filename=filename,
                              content_type=content_type, content=content,
                              source="customer" if actor.kind == "customer" else "staff",
                              uploaded_by=actor.user_id, document_type=document_type,
                              links=DocumentLinks(invoice_id=dispute.invoice_id,
                                                  dispute_id=dispute.id),
                              max_bytes=max_bytes)
    if request is not None:
        request_before = snapshot(request)
        require_transition("document_request", request.status, "submitted")
        request.status = "submitted"
        request.document_id = document.id
        request.fulfilled_at = now()
        if request.direction == "to_business":
            # The customer asked for this document; the business supplying it closes it.
            require_transition("document_request", "submitted", "accepted")
            request.status = "accepted"
            request.reviewed_by = actor.user_id
            request.reviewed_at = now()
        session.flush()
        audit(session, dispute.organization_id, actor, "document_request.fulfilled", request,
              request_before)
    if actor.kind == "customer" and dispute.status == "awaiting_customer":
        _transition(dispute, "reviewing")
    body = note or f"Uploaded {document.filename}"
    message = _message(session, dispute, "customer" if actor.kind == "customer" else "staff",
                       body, author_user_id=actor.user_id, document_id=document.id)
    audit(session, dispute.organization_id, actor, "dispute.document_uploaded", dispute, before)
    _notify_counterparty(session, dispute, actor, "Document uploaded", body[:300])
    return document, message


def review_document_request(session: Session, dispute: Dispute, request_id: UUID, actor: Actor,
                            decision: str, note: str | None) -> DocumentRequest:
    request = session.scalar(select(DocumentRequest).where(
        DocumentRequest.organization_id == dispute.organization_id,
        DocumentRequest.dispute_id == dispute.id,
        DocumentRequest.id == request_id).with_for_update())
    if request is None:
        raise NotFound("Document request not found")
    if request.direction != "to_customer":
        raise Conflict("Only documents requested from the customer are reviewed")
    before = snapshot(request)
    try:
        require_transition("document_request", request.status, decision)
    except ValueError as exc:
        raise Conflict(str(exc)) from exc
    request.status = decision
    request.reviewed_by = actor.user_id
    request.reviewed_at = now()
    request.review_note = note
    session.flush()
    text = f"Document {decision}" + (f": {note}" if note else "")
    _message(session, dispute, "system", text, author_user_id=actor.user_id)
    audit(session, dispute.organization_id, actor, f"document_request.{decision}", request,
          before)
    _notify_counterparty(session, dispute, actor, f"Document {decision}", text)
    return request


def resolve(session: Session, dispute: Dispute, actor: Actor, resolution: str,
            reason: str) -> Dispute:
    before = snapshot(dispute)
    _transition(dispute, resolution)
    dispute.resolution_reason = reason
    dispute.resolved_by = actor.user_id
    dispute.resolved_at = now()
    _message(session, dispute, "system", f"Request {resolution}: {reason}",
             author_user_id=actor.user_id)
    audit(session, dispute.organization_id, actor, f"dispute.{resolution}", dispute, before)
    _notify_counterparty(session, dispute, actor, f"Resolution request {resolution}", reason)
    return dispute


def detail(session: Session, dispute: Dispute) -> dict:
    messages = session.scalars(select(DisputeMessage).where(
        DisputeMessage.organization_id == dispute.organization_id,
        DisputeMessage.dispute_id == dispute.id)
        .order_by(DisputeMessage.created_at, DisputeMessage.id)).all()
    requests = session.scalars(select(DocumentRequest).where(
        DocumentRequest.organization_id == dispute.organization_id,
        DocumentRequest.dispute_id == dispute.id).order_by(DocumentRequest.created_at)).all()
    document_ids = {m.document_id for m in messages if m.document_id} | \
        {r.document_id for r in requests if r.document_id}
    documents = session.scalars(select(FinancialDocument).where(
        FinancialDocument.organization_id == dispute.organization_id,
        FinancialDocument.id.in_(document_ids) | (FinancialDocument.dispute_id == dispute.id))
        .order_by(FinancialDocument.created_at, FinancialDocument.id)).all()
    return {"dispute": dispute, "messages": messages, "document_requests": requests,
            "documents": documents}
