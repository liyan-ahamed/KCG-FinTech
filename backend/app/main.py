import logging
import time
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError

from app.api.health import router
from app.api.v1 import auth, invoices, organizations, portal
from app.api.v1.parties import customers_router, suppliers_router
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.core.telemetry import configure_telemetry

settings = get_settings()
configure_logging(settings.log_level)
logger = logging.getLogger(__name__)
app = FastAPI(title=settings.app_name, version="2.0.0",
              description="CashBridge API. Money is integer INR paise; times are UTC.")
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_allowed_origins or [settings.frontend_url],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PATCH", "DELETE"],
    allow_headers=["*"],
)
app.include_router(router)
for api_router in (auth.router, organizations.router, customers_router, suppliers_router,
                   invoices.router, portal.admin_router, portal.portal_router):
    app.include_router(api_router, prefix="/api/v1")
configure_telemetry(app=app)


@app.middleware("http")
async def log_request(request: Request, call_next):
    start = time.monotonic()
    request_id = str(uuid4())
    correlation_id = str(uuid4())
    try:
        response = await call_next(request)
    except Exception:
        logger.error("Request failed", extra={"request_id": request_id,
                     "correlation_id": correlation_id,
                     "duration_ms": round((time.monotonic() - start) * 1000, 2),
                     "error_category": "unhandled"})
        raise
    response.headers["X-Request-ID"] = request_id
    response.headers["X-Correlation-ID"] = correlation_id
    logger.info("Request completed", extra={"request_id": request_id,
                "correlation_id": correlation_id,
                "duration_ms": round((time.monotonic() - start) * 1000, 2),
                "error_category": "http_error" if response.status_code >= 400 else None})
    return response


@app.exception_handler(IntegrityError)
async def handle_integrity_error(request: Request, exc: IntegrityError) -> JSONResponse:
    # Concurrent writers can race past pre-checks; constraints remain the final guard.
    logger.warning("Integrity conflict", extra={"error_category": "integrity"})
    return JSONResponse(status_code=409, content={"detail": "Request conflicts with existing data"})


@app.exception_handler(Exception)
async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    logger.error("Unhandled error", extra={"error_category": type(exc).__name__})
    return JSONResponse(status_code=500, content={"detail": "Internal server error"})
