import logging

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from redis import Redis
from redis.exceptions import RedisError
from sqlalchemy.exc import SQLAlchemyError

from app.core.config import get_settings
from app.db.session import check_database

router = APIRouter(tags=["health"])
logger = logging.getLogger(__name__)


@router.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@router.get("/health/ready", response_model=None)
def readiness() -> dict[str, str] | JSONResponse:
    try:
        check_database()
        redis = Redis.from_url(get_settings().redis_url.get_secret_value(),
                               socket_connect_timeout=2, socket_timeout=2)
        try:
            redis.ping()
        finally:
            redis.close()
    except (SQLAlchemyError, RedisError, ValueError):
        logger.warning("Readiness dependency unavailable")
        return JSONResponse(status_code=503, content={"status": "unavailable"})
    return {"status": "ok"}


@router.get("/health/db", response_model=None)
def database_health() -> dict[str, str] | JSONResponse:
    try:
        check_database()
    except (SQLAlchemyError, ValueError):
        logger.warning("Database health check failed")
        return JSONResponse(status_code=503, content={"status": "unavailable"})
    return {"status": "ok"}
