"""A mountable health router and a standalone app for local checks."""

from typing import Literal

from fastapi import APIRouter, FastAPI
from pydantic import BaseModel


class HealthResponse(BaseModel):
    status: Literal["ok"]


router = APIRouter(prefix="/ml")


@router.get("/health", response_model=HealthResponse)
def health() -> HealthResponse:
    """Confirm that the ML integration module can serve HTTP requests."""
    return HealthResponse(status="ok")


app = FastAPI(title="CashBridge ML")
app.include_router(router)
