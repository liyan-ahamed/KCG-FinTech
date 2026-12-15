import logging
import re
import time
from uuid import uuid4

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse
from sqlalchemy.exc import IntegrityError

from app.api.health import router
from app.api.v1 import router as v1_router
from app.core.config import get_settings
from app.core.logging import configure_logging
from app.core.telemetry import configure_telemetry
from app.services.allocations import AllocationError
from app.services.common import DomainError

settings = get_settings()
configure_logging(settings.log_level)
logger = logging.getLogger(__name__)
app = FastAPI(title=settings.app_name, version="2.0.0",
              description="CashBridge API. Money is integer INR paise; times are UTC.")
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.cors_allowed_origins or [settings.frontend_url],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["*"],
    # Lets the browser read correlation headers for support and error reports.
    expose_headers=["X-Request-ID", "X-Correlation-ID"],
)
app.include_router(router)
app.include_router(v1_router)
configure_telemetry(app=app)
# Inbound correlation IDs are accepted only in this conservative form; anything else is replaced.
_CORRELATION_ID = re.compile(r"^[A-Za-z0-9._:-]{1,128}$")


# Multipart overhead allowed on top of the per-file limit (form fields and part headers).
_MULTIPART_OVERHEAD = 64 * 1024


@app.middleware("http")
async def limit_upload_size(request: Request, call_next):
    """Reject oversized uploads from Content-Length before the body is read or spooled."""
    if request.headers.get("content-type", "").startswith("multipart/form-data"):
        from app.api.v1.resolution_common import upload_limit
        length = request.headers.get("content-length")
        if length and length.isdigit() and int(length) > upload_limit() + _MULTIPART_OVERHEAD:
            return JSONResponse(status_code=413,
                                content={"detail": "Uploaded file exceeds the maximum size of "
                                                   f"{upload_limit()} bytes"})
    return await call_next(request)


@app.middleware("http")
async def log_request(request: Request, call_next):
    start = time.monotonic()
    request_id = str(uuid4())
    inbound = request.headers.get("X-Correlation-ID", "")
    correlation_id = inbound if _CORRELATION_ID.match(inbound) else str(uuid4())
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


@app.exception_handler(DomainError)
async def handle_domain_error(request: Request, exc: DomainError) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.detail})


@app.exception_handler(AllocationError)
async def handle_allocation_error(request: Request, exc: AllocationError) -> JSONResponse:
    return JSONResponse(status_code=409, content={"detail": str(exc)})


@app.exception_handler(Exception)
async def handle_unexpected_error(request: Request, exc: Exception) -> JSONResponse:
    logger.error("Unhandled error", extra={"error_category": type(exc).__name__})
    return JSONResponse(status_code=500, content={"detail": "Internal server error"})
