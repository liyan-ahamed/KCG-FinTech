"""Customers and suppliers share one implementation; archiving keeps financial history."""

from datetime import UTC, datetime
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import case, func, or_, select

from app.api.dependencies import DB, OrgContext, org_member
from app.api.pagination import DEFAULT_LIMIT, MAX_LIMIT, paginate
from app.api.v1.invoice_views import invoice_page
from app.core import roles
from app.models import Customer, Invoice, Supplier
from app.schemas.business import (
    CustomerCreate,
    CustomerResponse,
    InvoiceResponse,
    Page,
    PartyDetailResponse,
    PartyUpdate,
    SupplierCreate,
    SupplierResponse,
)
from app.services import audit
from app.services.invoices import outstanding_expr, today

FIELDS = ("name", "email", "phone", "external_ref", "address", "gstin", "archived_at")


def party_balance(db, org_id: UUID, party_column, party_id: UUID) -> dict:
    open_filter = Invoice.status == "issued"
    outstanding = case((open_filter, outstanding_expr), else_=0)
    overdue = case((open_filter & (Invoice.due_date < today()), outstanding_expr), else_=0)
    row = db.execute(select(func.count(Invoice.id),
                            func.count(case((open_filter, Invoice.id))),
                            func.coalesce(func.sum(case((open_filter, Invoice.total_paise),
                                                        else_=0)), 0),
                            func.coalesce(func.sum(outstanding), 0),
                            func.coalesce(func.sum(overdue), 0))
                     .where(Invoice.organization_id == org_id, party_column == party_id)).one()
    return {"invoice_count": row[0], "open_invoice_count": row[1],
            "total_invoiced_paise": int(row[2]), "outstanding_paise": int(row[3]),
            "overdue_paise": max(int(row[4]), 0)}


def build_router(model, entity: str, create_schema, response_schema, invoice_column) -> APIRouter:
    plural = f"{entity}s"
    router = APIRouter(prefix=f"/organizations/{{org_id}}/{plural}", tags=[plural])
    Reader = Annotated[OrgContext, Depends(org_member(*roles.READ))]
    Writer = Annotated[OrgContext, Depends(org_member(*roles.WRITE))]
    Archiver = Annotated[OrgContext, Depends(org_member(*roles.FINANCE))]

    def load(db, ctx: OrgContext, party_id: UUID, lock: bool = False):
        stmt = select(model).where(model.organization_id == ctx.organization_id,
                                   model.id == party_id)
        party = db.scalar(stmt.with_for_update() if lock else stmt)
        if party is None:
            raise HTTPException(status_code=404, detail=f"{entity.capitalize()} not found")
        return party

    def ensure_unique_ref(db, ctx: OrgContext, ref: str | None, exclude: UUID | None = None):
        if not ref:
            return
        stmt = select(model.id).where(model.organization_id == ctx.organization_id,
                                      model.external_ref == ref)
        if exclude:
            stmt = stmt.where(model.id != exclude)
        if db.scalar(stmt):
            raise HTTPException(status_code=409, detail="external_ref is already in use")

    def detail(db, ctx: OrgContext, party) -> dict:
        return {**response_schema.model_validate(party).model_dump(),
                "balance": party_balance(db, ctx.organization_id, invoice_column, party.id)}

    @router.get("", response_model=Page[response_schema], name=f"list_{plural}")
    def list_parties(ctx: Reader, db: DB,
                     q: Annotated[str | None, Query(max_length=200,
                                                    description="Search name, email, phone, ref")] = None,
                     archived: Annotated[bool | None, Query(
                         description="false (default) active only, true archived only, "
                                     "omit with include_archived for all")] = False,
                     include_archived: bool = False,
                     limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
                     cursor: str | None = None):
        stmt = select(model).where(model.organization_id == ctx.organization_id)
        if not include_archived:
            stmt = stmt.where(model.archived_at.is_not(None) if archived
                              else model.archived_at.is_(None))
        if q:
            pattern = f"%{q.strip()}%"
            stmt = stmt.where(or_(model.name.ilike(pattern), model.email.ilike(pattern),
                                  model.phone.ilike(pattern), model.external_ref.ilike(pattern)))
        rows, next_cursor = paginate(db, stmt, model, limit, cursor)
        return {"items": [r[0] for r in rows], "next_cursor": next_cursor}

    @router.post("", response_model=response_schema, status_code=status.HTTP_201_CREATED,
                 name=f"create_{entity}")
    def create_party(body: create_schema, ctx: Writer, db: DB):
        ensure_unique_ref(db, ctx, body.external_ref)
        party = model(organization_id=ctx.organization_id, **body.model_dump())
        db.add(party)
        db.flush()
        audit.record(db, action=f"{entity}.created", entity_type=entity, entity_id=party.id,
                     organization_id=ctx.organization_id, actor_id=ctx.user.id,
                     after=audit.snapshot(party, FIELDS))
        db.commit()
        return party

    @router.get("/{party_id}", response_model=PartyDetailResponse, name=f"get_{entity}")
    def get_party(party_id: UUID, ctx: Reader, db: DB):
        return detail(db, ctx, load(db, ctx, party_id))

    @router.patch("/{party_id}", response_model=PartyDetailResponse, name=f"update_{entity}")
    def update_party(party_id: UUID, body: PartyUpdate, ctx: Writer, db: DB):
        party = load(db, ctx, party_id, lock=True)
        changes = body.model_dump(exclude_unset=True)
        if changes.get("name", "") is None:
            raise HTTPException(status_code=422, detail="name cannot be null")
        ensure_unique_ref(db, ctx, changes.get("external_ref"), exclude=party.id)
        before = audit.snapshot(party, FIELDS)
        for field, value in changes.items():
            setattr(party, field, value)
        db.flush()
        audit.record(db, action=f"{entity}.updated", entity_type=entity, entity_id=party.id,
                     organization_id=ctx.organization_id, actor_id=ctx.user.id, before=before,
                     after=audit.snapshot(party, FIELDS))
        db.commit()
        return detail(db, ctx, party)

    def set_archived(party_id: UUID, ctx: OrgContext, db, archive: bool):
        party = load(db, ctx, party_id, lock=True)
        if (party.archived_at is not None) == archive:
            raise HTTPException(status_code=409,
                                detail=f"{entity.capitalize()} is already "
                                       f"{'archived' if archive else 'active'}")
        before = audit.snapshot(party, FIELDS)
        party.archived_at = datetime.now(UTC) if archive else None
        db.flush()
        audit.record(db, action=f"{entity}.{'archived' if archive else 'restored'}",
                     entity_type=entity, entity_id=party.id, organization_id=ctx.organization_id,
                     actor_id=ctx.user.id, before=before, after=audit.snapshot(party, FIELDS))
        db.commit()
        return detail(db, ctx, party)

    @router.post("/{party_id}/archive", response_model=PartyDetailResponse,
                 name=f"archive_{entity}")
    def archive_party(party_id: UUID, ctx: Archiver, db: DB):
        return set_archived(party_id, ctx, db, True)

    @router.post("/{party_id}/restore", response_model=PartyDetailResponse,
                 name=f"restore_{entity}")
    def restore_party(party_id: UUID, ctx: Archiver, db: DB):
        return set_archived(party_id, ctx, db, False)

    @router.get("/{party_id}/invoices", response_model=Page[InvoiceResponse],
                name=f"list_{entity}_invoices")
    def party_invoices(party_id: UUID, ctx: Reader, db: DB,
                       status_filter: Annotated[str | None, Query(alias="status")] = None,
                       limit: Annotated[int, Query(ge=1, le=MAX_LIMIT)] = DEFAULT_LIMIT,
                       cursor: str | None = None):
        load(db, ctx, party_id)
        stmt = select(Invoice).where(Invoice.organization_id == ctx.organization_id,
                                     invoice_column == party_id)
        if status_filter:
            stmt = stmt.where(Invoice.status == status_filter)
        return invoice_page(db, ctx.organization_id, stmt, limit, cursor)

    return router


customers_router = build_router(Customer, "customer", CustomerCreate, CustomerResponse,
                                Invoice.customer_id)
suppliers_router = build_router(Supplier, "supplier", SupplierCreate, SupplierResponse,
                                Invoice.supplier_id)
