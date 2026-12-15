"""Staff in-app notifications and notification preferences."""

from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from sqlalchemy import or_, select

from app.api.dependencies import DB, MEMBER_ROLES, StaffContext, org_member
from app.api.v1.resolution_common import Limit, paginate
from app.models import Notification, NotificationPreference
from app.models.business import NOTIFICATION_CATEGORIES
from app.schemas.resolution import (
    NotificationResponse,
    Page,
    PreferenceList,
    PreferenceUpdate,
)
from app.services.common import NotFound, now
from app.services.notifications import set_preference

router = APIRouter(prefix="/organizations/{org_id}", tags=["notifications"])
Member = Annotated[StaffContext, Depends(org_member(*MEMBER_ROLES))]


def _visible(ctx: StaffContext):
    return select(Notification).where(
        Notification.organization_id == ctx.organization_id,
        or_(Notification.recipient_type == "organization",
            (Notification.recipient_type == "user") & (Notification.user_id == ctx.user_id)))


@router.get("/notifications", response_model=Page[NotificationResponse])
def list_notifications(ctx: Member, db: DB, unread: bool = False, cursor: str | None = None,
                       limit: int = Limit):
    statement = _visible(ctx)
    if unread:
        statement = statement.where(Notification.read_at.is_(None))
    items, next_cursor = paginate(db, statement, Notification, cursor, limit)
    return {"items": items, "next_cursor": next_cursor}


@router.post("/notifications/{notification_id}/read", response_model=NotificationResponse)
def mark_read(notification_id: UUID, ctx: Member, db: DB):
    notification = db.scalar(_visible(ctx).where(Notification.id == notification_id))
    if notification is None:
        raise NotFound("Notification not found")
    notification.read_at = notification.read_at or now()
    db.commit()
    return notification


def preference_list(db, organization_id, *, user_id=None, customer_id=None) -> dict:
    statement = select(NotificationPreference).where(
        NotificationPreference.organization_id == organization_id)
    statement = statement.where(NotificationPreference.user_id == user_id if user_id
                                else NotificationPreference.customer_id == customer_id)
    stored = {p.category: p for p in db.scalars(statement)}
    return {"preferences": [
        {"category": category, "in_app": stored[category].in_app if category in stored else True,
         "email": stored[category].email if category in stored else False}
        for category in NOTIFICATION_CATEGORIES]}


@router.get("/notification-preferences", response_model=PreferenceList)
def get_preferences(ctx: Member, db: DB):
    return preference_list(db, ctx.organization_id, user_id=ctx.user_id)


@router.put("/notification-preferences", response_model=PreferenceList)
def update_preferences(body: PreferenceUpdate, ctx: Member, db: DB):
    for item in body.preferences:
        set_preference(db, ctx.organization_id, item.category, item.in_app, item.email,
                       user_id=ctx.user_id)
    db.commit()
    return preference_list(db, ctx.organization_id, user_id=ctx.user_id)
