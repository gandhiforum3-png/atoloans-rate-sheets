"""
ATOLoan rate sheet service: parses lender rate sheet PDFs with Claude and
ingests them into the shared atoloan database.
"""
import logging

from fastapi import FastAPI

from app.api.health import router as health_router
from app.api.rate_sheets import router as rate_sheets_router
from app.core.config import get_settings

logging.basicConfig(level=logging.INFO)

_docs = get_settings().enable_docs
app = FastAPI(
    title="ATOLoan Rate Sheets",
    docs_url="/docs" if _docs else None,
    redoc_url="/redoc" if _docs else None,
    openapi_url="/openapi.json" if _docs else None,
)

app.include_router(health_router)
app.include_router(rate_sheets_router)
