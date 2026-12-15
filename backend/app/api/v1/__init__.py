from fastapi import APIRouter

from app.api.v1 import negotiation, notifications, portal, resolution

router = APIRouter(prefix="/api/v1")
router.include_router(resolution.router)
router.include_router(negotiation.router)
router.include_router(notifications.router)
router.include_router(portal.router)
