"""All versioned routes, mounted under /api/v1 by app.main."""

from fastapi import APIRouter

from app.api.v1 import (
    auth,
    finance,
    finance_financing,
    finance_reports,
    invoices,
    negotiation,
    notifications,
    organizations,
    payments,
    portal,
    portal_payments,
    portal_resolution,
    resolution,
    webhooks,
)
from app.api.v1.parties import customers_router, suppliers_router

router = APIRouter(prefix="/api/v1")
for sub_router in (auth.router, organizations.router, customers_router, suppliers_router,
                   invoices.router, portal.admin_router, portal.portal_router,
                   payments.router, portal_payments.router, webhooks.router,
                   resolution.router, negotiation.router, notifications.router,
                   portal_resolution.router, finance.router, finance_financing.router,
                   finance_reports.router):
    router.include_router(sub_router)
