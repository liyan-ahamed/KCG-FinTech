from fastapi import APIRouter

from app.api.v1 import payments, portal, webhooks

router = APIRouter(prefix="/api/v1")
router.include_router(payments.router)
router.include_router(portal.router)
router.include_router(webhooks.router)
