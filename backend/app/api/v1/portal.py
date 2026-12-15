from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header, HTTPException, Query, status
from sqlalchemy import select

from app.api.dependencies import DB, OrgContext, org_member
from app.api.pagination import DEFAULT_LIMIT, MAX_LIMIT, paginate
from app.api.v1.invoice_views import summarize
from app.core import roles
from app.models import Customer, Invoice, Organization, PaymentAgreement, PortalToken
from app.schemas.business import (
    InvoiceItemResponse,
    Page,
    PortalInvoiceDetailResponse,
    PortalInvoiceResponse,
    PortalTokenCreate,
    PortalTokenIssued,
    PortalTokenResponse,
)
from app.services import audit, portal
from app.services import invoices as svc

admin_router = APIRouter(prefix="/organizations/{org_id}", tags=["portal tokens"])
portal_router = APIRouter(prefix="/portal", tags=["portal"])
Reader = Annotated[OrgContext, Depends(org_member(*roles.READ))]
Writer = Annotated[OrgContext, Depends(org_member(*roles.WRITE))]
TOKEN_FIELDS = ("customer_id", "invoice_id", "expires_at", "revoked_at")


def _issued(token: PortalToken, raw: str, url: str) -> dict:
    return {**PortalTokenResponse.model_validate(token, from_attributes=True).model_dump(),
            "token": raw, "url": url}


def _create(db, ctx: OrgContext, customer_id: UUID, invoice_id: UUID | None,
            body: PortalTokenCreate) -> dict:
    try:
        token, raw, url = portal.issue(db, ctx.organization_id, customer_id, invoice_id,
                                       body.expires_at, ctx.user.id)
    except portal.PortalError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    audit.record(db, action="portal_token.created", entity_type="portal_token",
                 entity_id=token.id, organization_id=ctx.organization_id, actor_id=ctx.user.id,
                 after=audit.snapshot(token, TOKEN_FIELDS))
    db.commit()
    return _issued(token, raw, url)


@admin_router.post("/invoices/{invoice_id}/portal-tokens", response_model=PortalTokenIssued,
                   status_code=status.HTTP_201_CREATED)
def create_invoice_portal_token(invoice_id: UUID, body: PortalTokenCreate, ctx: Writer, db: DB):
    """Invoice-scoped portal link: the holder sees only this invoice."""
    invoice = db.scalar(select(Invoice).where(Invoice.organization_id == ctx.organization_id,
                                              Invoice.id == invoice_id))
    if invoice is None:
        raise HTTPException(status_code=404, detail="Invoice not found")
    if invoice.kind != "receivable" or invoice.status != "issued":
        raise HTTPException(status_code=409,
                            detail="Portal links are only available for issued receivable invoices")
    return _create(db, ctx, invoice.customer_id, invoice.id, body)


@admin_router.post("/customers/{customer_id}/portal-tokens", response_model=PortalTokenIssued,
                   status_code=status.HTTP_201_CREATED)
def create_customer_portal_token(customer_id: UUID, body: PortalTokenCreate, ctx: Writer, db: DB):
    """Customer-scoped portal link: the holder sees this customer's issued invoices."""
    customer = db.scalar(select(Customer).where(Customer.organization_id == ctx.organization_id,
                                                Customer.id == customer_id))
    if customer is None:
        raise HTTPException(status_code=404, detail="Customer not found")
    if customer.archived_at is not None:
        raise HTTPException(status_code=409, detail="Customer is archived")
    return _create(db, ctx, customer.id, None, body)


@admin_router.get("/portal-tokens", response_model=Page[PortalTokenResponse])
def list_portal_tokens(ctx: Reader, db: DB, customer_id: UUID | None = None,
                       invoice_id: UUID | None = None, active: bool | None = None,
                       limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
                       cursor: str | None = None):
    stmt = select(PortalToken).where(PortalToken.organization_id == ctx.organization_id)
    if customer_id:
        stmt = stmt.where(PortalToken.customer_id == customer_id)
    if invoice_id:
        stmt = stmt.where(PortalToken.invoice_id == invoice_id)
    if active is not None:
        is_active = PortalToken.revoked_at.is_(None) & (PortalToken.expires_at > datetime.now(UTC))
        stmt = stmt.where(is_active if active else ~is_active)
    rows, next_cursor = paginate(db, stmt, PortalToken, limit, cursor)
    return {"items": [r[0] for r in rows], "next_cursor": next_cursor}


@admin_router.post("/portal-tokens/{token_id}/revoke", response_model=PortalTokenResponse)
def revoke_portal_token(token_id: UUID, ctx: Writer, db: DB):
    token = db.scalar(select(PortalToken).where(PortalToken.organization_id == ctx.organization_id,
                                                PortalToken.id == token_id).with_for_update())
    if token is None:
        raise HTTPException(status_code=404, detail="Portal token not found")
    if token.revoked_at is None:
        before = audit.snapshot(token, TOKEN_FIELDS)
        token.revoked_at = datetime.now(UTC)
        db.flush()
        audit.record(db, action="portal_token.revoked", entity_type="portal_token",
                     entity_id=token.id, organization_id=ctx.organization_id,
                     actor_id=ctx.user.id, before=before,
                     after=audit.snapshot(token, TOKEN_FIELDS))
        db.commit()
    return token


# Public portal, authenticated by the X-Portal-Token header -----------------------------------

def portal_token(db: DB,
                 x_portal_token: Annotated[str | None, Header()] = None) -> PortalToken:
    try:
        return portal.authenticate(db, x_portal_token or "")
    except portal.PortalError:
        raise HTTPException(status_code=401, detail="Invalid or expired portal link")


PortalAuth = Annotated[PortalToken, Depends(portal_token)]


def _portal_view(db, token: PortalToken, invoices: list[Invoice]) -> list[dict]:
    org = db.get(Organization, token.organization_id)
    customer = db.get(Customer, token.customer_id)
    allowed = set(PortalInvoiceResponse.model_fields)
    agreements = dict(db.execute(select(PaymentAgreement.invoice_id, PaymentAgreement.id).where(
        PaymentAgreement.organization_id == token.organization_id,
        PaymentAgreement.invoice_id.in_([i.id for i in invoices]),
        PaymentAgreement.status == "accepted")).all()) if invoices else {}
    return [{**{k: v for k, v in row.items() if k in allowed},
             "organization": {"name": org.name}, "customer_name": customer.name,
             "active_agreement_id": agreements.get(row["id"])}
            for row in summarize(db, token.organization_id, invoices)]


def _portal_invoice(db, token: PortalToken, invoice_id: UUID) -> Invoice:
    invoice = db.scalar(portal.visible_invoices(token).where(Invoice.id == invoice_id))
    if invoice is None:
        raise HTTPException(status_code=404, detail="Invoice not found")
    return invoice


def _portal_payments(db, invoice: Invoice) -> list[dict]:
    return [{"amount_paise": p["amount_paise"], "method": p["method"],
             "paid_at": p["allocated_at"]}
            for p in svc.payment_history(db, invoice.organization_id, invoice.id)
            if p["allocation_status"] == "active" and p["payment_status"] == "confirmed"]


@portal_router.get("/invoices", response_model=Page[PortalInvoiceResponse])
def portal_invoices(token: PortalAuth, db: DB):
    invoices = list(db.scalars(portal.visible_invoices(token)
                               .order_by(Invoice.issued_at.desc()).limit(MAX_LIMIT)))
    db.commit()  # persist last_used_at
    return {"items": _portal_view(db, token, invoices), "next_cursor": None}


@portal_router.get("/invoices/{invoice_id}", response_model=PortalInvoiceDetailResponse)
def portal_invoice(invoice_id: UUID, token: PortalAuth, db: DB):
    invoice = _portal_invoice(db, token, invoice_id)
    (view,) = _portal_view(db, token, [invoice])
    view["items"] = [InvoiceItemResponse.model_validate(i).model_dump()
                     for i in svc.load_items(db, invoice)]
    view["payments"] = _portal_payments(db, invoice)
    audit.record(db, action="portal.invoice_viewed", entity_type="invoice", entity_id=invoice.id,
                 organization_id=token.organization_id,
                 after={"portal_token_id": str(token.id)})
    db.commit()
    return view

