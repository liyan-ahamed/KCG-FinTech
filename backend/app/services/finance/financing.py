"""SIMULATED invoice financing assistance.

CashBridge is not a lender. Nothing here assesses credit, contacts a lender, opens a TReDS
application or moves money. Offers are computed from fixed illustrative profiles so a business
can understand typical invoice-discounting economics; actual financing requires an authorised
financial partner.

Prototype eligibility rules (all must hold):
  receivable invoice, status issued, outstanding balance above zero, no unresolved dispute,
  no active payment agreement, not more than MAX_OVERDUE_DAYS overdue, due within
  MAX_DAYS_TO_DUE days, outstanding at least MIN_OUTSTANDING_PAISE, and no other active
  simulated financing request for the same invoice.
"""

from dataclasses import dataclass
from datetime import date, timedelta
from uuid import UUID

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from app.models import (
    Customer,
    FinancialDocument,
    FinancingOffer,
    FinancingRequest,
    Invoice,
    InvoiceItem,
)
from app.models.business import ACTIVE_FINANCING_STATUSES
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
from app.services.finance.money import interest_half_up, share_floor, share_half_up
from app.services.finance.receivables import OpenInvoice, open_invoices

DISCLAIMER = ("Simulation only. CashBridge is not a lender and has not assessed eligibility, "
              "credit or pricing. No application has been sent to any lender or TReDS platform "
              "and no funds will be disbursed. Actual financing requires an authorised "
              "financial partner.")
MAX_OVERDUE_DAYS = 30
MAX_DAYS_TO_DUE = 180
MIN_OUTSTANDING_PAISE = 1_000_000  # Rs 10,000
COLLECTION_BUFFER_DAYS = 15
DISBURSAL_DAYS = 5


@dataclass(frozen=True)
class Profile:
    code: str
    label: str
    advance_rate_bps: int
    annual_rate_bps: int
    processing_fee_bps: int


PROFILES = (
    Profile("illustrative_a", "Illustrative profile A (lower advance, lower cost)", 7_500,
            1_400, 50),
    Profile("illustrative_b", "Illustrative profile B (balanced)", 8_500, 1_650, 75),
    Profile("illustrative_c", "Illustrative profile C (higher advance, higher cost)", 9_000,
            1_950, 100),
)
MAX_ADVANCE_RATE_BPS = max(p.advance_rate_bps for p in PROFILES)

TRANSITIONS = {
    "draft": {"offers_generated", "withdrawn"},
    "offers_generated": {"offers_generated", "offer_selected", "withdrawn"},
    "offer_selected": {"offers_generated", "simulated_submitted", "withdrawn"},
    "simulated_submitted": {"withdrawn", "closed"},
    "withdrawn": set(),
    "closed": set(),
}


def _active_request_id(session: Session, organization_id: UUID, invoice_id: UUID) -> UUID | None:
    return session.scalar(select(FinancingRequest.id).where(
        FinancingRequest.organization_id == organization_id,
        FinancingRequest.invoice_id == invoice_id,
        FinancingRequest.status.in_(ACTIVE_FINANCING_STATUSES)))


def eligibility(session: Session, organization_id: UUID, invoice: OpenInvoice | None,
                invoice_row: Invoice, today: date, *, ignore_request: UUID | None = None
                ) -> dict:
    reasons: list[dict] = []

    def fail(code: str, message: str) -> None:
        reasons.append({"code": code, "message": message})

    if invoice_row.kind != "receivable":
        fail("not_receivable", "Only customer (receivable) invoices can be financed")
    if invoice_row.status == "void":
        fail("cancelled", "The invoice is void (cancelled)")
    elif invoice_row.status != "issued":
        fail("not_issued", "Only issued invoices can be financed")
    if invoice is None or invoice.outstanding_paise <= 0:
        if invoice_row.status == "issued":
            fail("fully_paid", "The invoice has no outstanding balance")
    else:
        if invoice.has_unresolved_dispute:
            fail("disputed", "The invoice has an unresolved dispute")
        if invoice.active_agreement_id is not None:
            fail("renegotiated", "The invoice has an active payment agreement")
        if invoice.due_date is None:
            fail("no_due_date", "The invoice has no due date")
        else:
            if invoice.days_past_due(today) > MAX_OVERDUE_DAYS:
                fail("overdue_too_long", f"The invoice is more than {MAX_OVERDUE_DAYS} days "
                                         "overdue")
            if (invoice.due_date - today).days > MAX_DAYS_TO_DUE:
                fail("due_too_far", f"The invoice is due more than {MAX_DAYS_TO_DUE} days ahead")
        if invoice.outstanding_paise < MIN_OUTSTANDING_PAISE:
            fail("below_minimum", "Outstanding balance is below the prototype minimum of "
                                  "Rs 10,000")
    active = _active_request_id(session, organization_id, invoice_row.id)
    if active is not None and active != ignore_request:
        fail("already_committed", "The invoice already has an active simulated financing "
                                  "request")
    return {"eligible": not reasons, "reasons": reasons,
            "rules_version": "prototype-2026-12",
            "note": "Prototype screening rules only; not a lender eligibility decision."}


def document_check(session: Session, invoice_row: Invoice) -> dict:
    org = invoice_row.organization_id
    items = session.scalar(select(func.count(InvoiceItem.id)).where(
        InvoiceItem.organization_id == org, InvoiceItem.invoice_id == invoice_row.id)) or 0
    documents = session.scalar(select(func.count(FinancialDocument.id)).where(
        FinancialDocument.organization_id == org,
        FinancialDocument.invoice_id == invoice_row.id)) or 0
    customer = session.scalar(select(Customer).where(Customer.organization_id == org,
                                                     Customer.id == invoice_row.customer_id)) \
        if invoice_row.customer_id else None
    checks = [
        ("issue_date", "Invoice issue date recorded", True, invoice_row.issue_date is not None),
        ("due_date", "Invoice due date recorded", True, invoice_row.due_date is not None),
        ("line_items", "Invoice has line items", True, items > 0),
        ("supporting_document", ("At least one supporting document attached (invoice copy, "
         "purchase order or proof of delivery)"), True, documents > 0),
        ("customer_gstin", "Customer GSTIN recorded", False,
         bool(customer and customer.gstin)),
        ("customer_contact", "Customer email recorded", False,
         bool(customer and customer.email)),
    ]
    rows = [{"code": code, "label": label, "required": required, "satisfied": ok}
            for code, label, required, ok in checks]
    missing = [r["code"] for r in rows if r["required"] and not r["satisfied"]]
    return {"complete": not missing, "missing_required": missing, "checks": rows,
            "supporting_document_count": documents}


def _invoice(session: Session, organization_id: UUID, invoice_id: UUID, *,
             lock: bool = False) -> tuple[Invoice, OpenInvoice | None]:
    statement = select(Invoice).where(Invoice.organization_id == organization_id,
                                      Invoice.id == invoice_id)
    if lock:
        statement = statement.with_for_update()
    row = session.scalar(statement)
    if row is None:
        raise NotFound("Invoice not found")
    found = open_invoices(session, organization_id, row.kind, include_settled=True,
                          invoice_ids=[row.id]) if row.status == "issued" else []
    return row, (found[0] if found else None)


def candidates(session: Session, organization_id: UUID, *, include_ineligible: bool = False
               ) -> list[dict]:
    today = business_today()
    rows = []
    invoices = open_invoices(session, organization_id, "receivable")
    invoice_rows = {i.id: i for i in session.scalars(select(Invoice).where(
        Invoice.organization_id == organization_id,
        Invoice.id.in_([inv.id for inv in invoices])))}
    for invoice in invoices:
        row = invoice_rows[invoice.id]
        check = eligibility(session, organization_id, invoice, row, today)
        if not check["eligible"] and not include_ineligible:
            continue
        documents = document_check(session, row)
        rows.append({**invoice.as_dict(today), "eligibility": check, "documents": documents,
                     "indicative_max_advance_paise": share_floor(invoice.outstanding_paise,
                                                                 MAX_ADVANCE_RATE_BPS)
                     if check["eligible"] else 0,
                     "simulated": True})
    return rows


def tenor_days(due_date: date, today: date) -> int:
    return max((due_date - today).days, 0) + COLLECTION_BUFFER_DAYS


def compute_offer(profile: Profile, outstanding_paise: int, requested_paise: int,
                  due_date: date, today: date) -> dict:
    """Illustrative invoice-discounting arithmetic (interest and fee deducted upfront)."""
    advance = min(requested_paise, share_floor(outstanding_paise, profile.advance_rate_bps))
    tenor = tenor_days(due_date, today)
    interest = interest_half_up(advance, profile.annual_rate_bps, tenor)
    fee = share_half_up(advance, profile.processing_fee_bps)
    net = advance - interest - fee
    cost = interest + fee
    effective = (cost * 10_000 * 365) // (net * tenor) if net > 0 and tenor > 0 else 0
    return {
        "profile_code": profile.code, "profile_label": profile.label,
        "advance_rate_bps": profile.advance_rate_bps, "annual_rate_bps": profile.annual_rate_bps,
        "processing_fee_bps": profile.processing_fee_bps, "tenor_days": tenor,
        "advance_paise": advance, "interest_paise": interest, "processing_fee_paise": fee,
        "fee_paise": cost, "net_disbursal_paise": net, "repayment_paise": advance,
        "effective_annual_cost_bps": effective,
        "assumptions": {
            "method": "Interest (simple, actual/365) and processing fee are deducted from the "
                      "advance; the advance is repaid from the customer's payment.",
            "advance": f"min(requested, outstanding x {profile.advance_rate_bps} bps), "
                       "rounded down to the paise",
            "tenor": f"days until due date + {COLLECTION_BUFFER_DAYS} days collection buffer",
            "rounding": "interest and fee rounded half up to the paise",
            "excludes": "GST on fees, stamp duty, lender-specific charges and credit "
                        "assessment outcomes",
            "recourse": "If the customer pays less than the advance, the business repays the "
                        "difference",
        },
    }


def get_request(session: Session, organization_id: UUID, request_id: UUID, *,
                lock: bool = False) -> FinancingRequest:
    statement = select(FinancingRequest).where(FinancingRequest.organization_id == organization_id,
                                               FinancingRequest.id == request_id)
    if lock:
        statement = statement.with_for_update()
    request = session.scalar(statement)
    if request is None:
        raise NotFound("Financing request not found")
    return request


def offers_for(session: Session, request: FinancingRequest) -> list[FinancingOffer]:
    return list(session.scalars(select(FinancingOffer).where(
        FinancingOffer.organization_id == request.organization_id,
        FinancingOffer.request_id == request.id)
        .order_by(FinancingOffer.created_at, FinancingOffer.profile_code)))


def _transition(request: FinancingRequest, target: str) -> None:
    if target not in TRANSITIONS[request.status]:
        raise Conflict(f"Cannot move a {request.status} financing request to {target}")
    request.status = target


def _recheck(session: Session, request: FinancingRequest, *, lock: bool = True
             ) -> tuple[Invoice, OpenInvoice]:
    row, invoice = _invoice(session, request.organization_id, request.invoice_id, lock=lock)
    check = eligibility(session, request.organization_id, invoice, row, business_today(),
                        ignore_request=request.id)
    if not check["eligible"]:
        request.eligibility = check
        raise Conflict("The invoice is no longer eligible for simulated financing: "
                       + "; ".join(r["message"] for r in check["reasons"]))
    return row, invoice


def create_request(session: Session, organization_id: UUID, actor: Actor, invoice_id: UUID,
                   requested_paise: int | None) -> FinancingRequest:
    row, invoice = _invoice(session, organization_id, invoice_id, lock=True)
    check = eligibility(session, organization_id, invoice, row, business_today())
    if not check["eligible"]:
        raise Conflict("Invoice is not eligible for simulated financing: "
                       + "; ".join(r["message"] for r in check["reasons"]))
    maximum = share_floor(invoice.outstanding_paise, MAX_ADVANCE_RATE_BPS)
    requested = requested_paise or maximum
    if requested > maximum:
        raise BadRequest(f"Requested amount exceeds the indicative maximum advance of "
                         f"{maximum} paise")
    request = FinancingRequest(organization_id=organization_id, invoice_id=invoice_id,
                               requested_paise=requested, status="draft",
                               invoice_outstanding_paise=invoice.outstanding_paise,
                               eligibility=check, document_check=document_check(session, row),
                               created_by=actor.user_id,
                               status_reason="Simulated request created; nothing was sent to "
                                             "any lender.")
    session.add(request)
    try:
        session.flush()
    except IntegrityError as exc:
        raise Conflict("The invoice already has an active simulated financing request") from exc
    audit(session, organization_id, actor, "financing_request.created", request, None)
    return request


def generate_offers(session: Session, organization_id: UUID, request_id: UUID,
                    actor: Actor) -> list[FinancingOffer]:
    request = get_request(session, organization_id, request_id, lock=True)
    if request.status not in ("draft", "offers_generated", "offer_selected"):
        raise Conflict(f"Offers cannot be generated for a {request.status} request")
    row, invoice = _recheck(session, request)
    documents = document_check(session, row)
    request.document_check = documents
    if not documents["complete"]:
        raise Conflict("Supporting documents are incomplete: "
                       + ", ".join(documents["missing_required"]))
    before = snapshot(request)
    for offer in offers_for(session, request):
        if offer.status in ("generated", "selected"):
            offer.status = "superseded"
    today = business_today()
    requested = min(request.requested_paise,
                    share_floor(invoice.outstanding_paise, MAX_ADVANCE_RATE_BPS))
    created = []
    for profile in PROFILES:
        values = compute_offer(profile, invoice.outstanding_paise, requested, invoice.due_date,
                               today)
        if values["net_disbursal_paise"] <= 0:
            continue
        offer = FinancingOffer(organization_id=organization_id, request_id=request.id,
                               status="generated", **values)
        session.add(offer)
        created.append(offer)
    request.invoice_outstanding_paise = invoice.outstanding_paise
    request.selected_offer_id = None
    _transition(request, "offers_generated")
    request.status_reason = "Illustrative offers generated from fixed prototype profiles."
    session.flush()
    audit(session, organization_id, actor, "financing_request.offers_generated", request, before)
    return created


def compare(offers: list[FinancingOffer]) -> dict:
    live = [o for o in offers if o.status in ("generated", "selected")]
    if not live:
        return {"lowest_cost_offer_id": None, "highest_net_disbursal_offer_id": None,
                "lowest_effective_rate_offer_id": None}
    return {
        "lowest_cost_offer_id": min(live, key=lambda o: (o.fee_paise, o.profile_code)).id,
        "highest_net_disbursal_offer_id": max(
            live, key=lambda o: (o.net_disbursal_paise, o.profile_code)).id,
        "lowest_effective_rate_offer_id": min(
            live, key=lambda o: (o.effective_annual_cost_bps, o.profile_code)).id,
    }


def select_offer(session: Session, organization_id: UUID, request_id: UUID, offer_id: UUID,
                 actor: Actor) -> FinancingRequest:
    request = get_request(session, organization_id, request_id, lock=True)
    if request.status not in ("offers_generated", "offer_selected"):
        raise Conflict(f"An offer cannot be selected for a {request.status} request")
    _recheck(session, request)
    offers = offers_for(session, request)
    chosen = next((o for o in offers if o.id == offer_id), None)
    if chosen is None:
        raise NotFound("Offer not found")
    if chosen.status not in ("generated", "selected"):
        raise Conflict("This offer has been superseded; generate offers again")
    before = snapshot(request)
    for offer in offers:
        if offer.status in ("generated", "selected"):
            offer.status = "selected" if offer.id == chosen.id else "declined"
    request.selected_offer_id = chosen.id
    request.status = "offer_selected"
    request.status_reason = "Illustrative offer selected for comparison; nothing was accepted."
    session.flush()
    audit(session, organization_id, actor, "financing_request.offer_selected", request, before)
    return request


def submit_simulation(session: Session, organization_id: UUID, request_id: UUID,
                      actor: Actor) -> FinancingRequest:
    request = get_request(session, organization_id, request_id, lock=True)
    if request.status != "offer_selected":
        raise Conflict("Select an illustrative offer before marking the simulation submitted")
    _recheck(session, request)
    before = snapshot(request)
    _transition(request, "simulated_submitted")
    request.status_reason = ("Marked as a simulated application. Nothing was sent to a lender "
                             "or TReDS platform; contact an authorised financial partner for "
                             "real financing.")
    session.flush()
    audit(session, organization_id, actor, "financing_request.simulated_submitted", request,
          before)
    return request


def finish(session: Session, organization_id: UUID, request_id: UUID, actor: Actor,
           target: str, reason: str | None) -> FinancingRequest:
    request = get_request(session, organization_id, request_id, lock=True)
    before = snapshot(request)
    _transition(request, target)
    request.closed_at = now()
    request.status_reason = (reason or f"Simulated request {target}.")[:500]
    session.flush()
    audit(session, organization_id, actor, f"financing_request.{target}", request, before)
    return request


def request_view(session: Session, request: FinancingRequest) -> dict:
    offers = offers_for(session, request)
    row, invoice = _invoice(session, request.organization_id, request.invoice_id)
    attention = []
    if request.status in ACTIVE_FINANCING_STATUSES:
        check = eligibility(session, request.organization_id, invoice, row, business_today(),
                            ignore_request=request.id)
        attention = check["reasons"]
    return {"request": request, "invoice_number": row.number,
            "current_outstanding_paise": invoice.outstanding_paise if invoice else 0,
            "offers": offers, "comparison": compare(offers),
            "requires_attention": attention, "simulated": True, "disclaimer": DISCLAIMER}


def best_illustrative_terms(invoice: OpenInvoice, today: date) -> dict | None:
    """Cheapest profile by total cost; used by rescue options and simulations."""
    if invoice.due_date is None:
        return None
    options = [compute_offer(p, invoice.outstanding_paise,
                             share_floor(invoice.outstanding_paise, p.advance_rate_bps),
                             invoice.due_date, today) for p in PROFILES]
    options = [o for o in options if o["net_disbursal_paise"] > 0]
    return min(options, key=lambda o: (o["fee_paise"], o["profile_code"])) if options else None


def disbursal_date(today: date) -> date:
    return today + timedelta(days=DISBURSAL_DAYS)
