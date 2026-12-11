"""
Rate sheet pipeline endpoints.

  POST /rate-sheets/parse     PDF(s) → structured rate sheet JSON (nothing saved)
  POST /rate-sheets/ingest    rate sheet JSON → bank_info / rate_policy_items / loan_program_items
  POST /rate-sheets/pipeline  one PDF → parse → ingest, in a single call

Each takes atoloan-backend's service token with the route's scope (app/core/security.py).
"""
import logging
import re
from pathlib import Path
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, UploadFile
from pydantic import ValidationError
from sqlalchemy.ext.asyncio import AsyncConnection
from starlette.datastructures import UploadFile as StarletteUpload

from app.core.config import get_settings
from app.core.security import require_service
from app.db import get_conn, get_engine
from app.models.rate_sheet import CreditUnionRateSheet
from app.services.ingestion import ingest_rate_sheet
from app.services.parser import parse_rate_sheet_pdf

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/rate-sheets", tags=["rate-sheets"])


def _name_from_filename(filename: str) -> Optional[str]:
    """
    Last-resort fallback when extraction still can't find an institution
    name. Rate sheet filenames in this domain routinely encode the credit
    union's name (e.g. "SF FIRE CU.pdf"), so strip the extension/date-ish
    noise and use what's left as a best-effort guess.
    """
    stem = Path(filename).stem
    # Drop leading upload-style timestamps like "20260603_232923_"
    stem = re.sub(r"^\d{6,}[_-]\d{4,}[_-]?", "", stem)
    stem = re.sub(r"[_\-]+", " ", stem).strip()
    return stem or None


def _ensure_credit_union_name(rate_sheet_data: dict, filename: str) -> None:
    """Fill a missing institution name from the filename, flagged for review."""
    info = rate_sheet_data.setdefault("credit_union_info", {}) or {}
    rate_sheet_data["credit_union_info"] = info
    if (info.get("name") or "").strip():
        return
    inferred = _name_from_filename(filename)
    if not inferred:
        return
    logger.warning(
        "No name extracted for %s — using filename-derived name %r; flag for review",
        filename, inferred,
    )
    info["name"] = inferred
    info["name_inferred_from_filename"] = True


def _is_pdf(upload: StarletteUpload) -> bool:
    return upload.content_type == "application/pdf" or (upload.filename or "").lower().endswith(".pdf")


async def _read_upload(upload: StarletteUpload) -> tuple[str, bytes]:
    limit = get_settings().max_rate_sheet_bytes
    content = await upload.read(limit + 1)
    if len(content) > limit:
        raise HTTPException(status_code=413, detail=f"rate sheet exceeds {limit // (1024 * 1024)} MB")
    return Path(upload.filename or "rate-sheet.pdf").name, content


async def _parse(filename: str, content: bytes) -> tuple[Optional[dict], Optional[str]]:
    """(rate_sheet, None) on success, (None, user-safe error) on failure."""
    try:
        rate_sheet = (await parse_rate_sheet_pdf(content)).model_dump()
    except ValueError as exc:  # our own, user-safe messages
        logger.exception("Rate sheet parse failed for %s", filename)
        return None, str(exc)
    except Exception:
        logger.exception("Rate sheet parse failed for %s", filename)
        return None, "rate sheet could not be parsed"
    _ensure_credit_union_name(rate_sheet, filename)
    return rate_sheet, None


def _validated(payload) -> dict:
    """Only fields the schema knows about reach the database."""
    try:
        return CreditUnionRateSheet.model_validate(payload).model_dump(mode="json")
    except (ValidationError, ValueError) as exc:
        raise HTTPException(status_code=422, detail="payload is not a valid rate sheet") from exc


async def _ingest(conn: AsyncConnection, sheet: dict) -> dict:
    bank_name = (sheet.get("credit_union_info") or {}).get("name") or "Unknown"
    try:
        return await ingest_rate_sheet(conn, sheet)
    except ValueError as exc:  # e.g. no credit union name to upsert by
        raise HTTPException(status_code=422, detail=str(exc)) from exc
    except Exception as exc:
        logger.exception("Failed to upsert rate sheet for %s", bank_name)
        raise HTTPException(status_code=500, detail="database upsert failed") from exc


@router.post("/parse", dependencies=[Depends(require_service("ratesheets:parse"))])
async def parse(request: Request) -> dict:
    """Parse every PDF in a multipart upload. Other form fields are echoed back
    under "fields"; non-PDF files are listed with rate_sheet null."""
    content_type = request.headers.get("content-type", "")
    if "multipart/form-data" not in content_type and "application/x-www-form-urlencoded" not in content_type:
        raise HTTPException(status_code=415, detail="send the rate sheet as multipart/form-data")

    form = await request.form()
    fields: dict = {}
    files: list = []
    for key, value in form.multi_items():
        if not isinstance(value, StarletteUpload):
            fields.setdefault(key, []).append(value)
            continue
        filename, content = await _read_upload(value)
        rate_sheet, parse_error = await _parse(filename, content) if _is_pdf(value) else (None, None)
        files.append({"filename": filename, "parse_error": parse_error, "rate_sheet": rate_sheet})

    logger.info("parse completed: %d files processed", len(files))
    return {"status": "ok", "fields": fields, "files": files}


@router.post("/ingest", dependencies=[Depends(require_service("ratesheets:ingest"))])
async def ingest(request: Request, conn: AsyncConnection = Depends(get_conn)) -> dict:
    """Upsert a full rate sheet (keyed by credit union name). New lenders are
    stored as approval_status 'pending' until an admin approves them."""
    try:
        payload = await request.json()
    except ValueError as exc:
        raise HTTPException(status_code=422, detail="payload is not a valid rate sheet") from exc
    sheet = _validated(payload)
    logger.info("ingest called for bank: %s", (sheet.get("credit_union_info") or {}).get("name"))
    return {"status": "success", **await _ingest(conn, sheet)}


@router.post("/pipeline", dependencies=[Depends(require_service("ratesheets:parse", "ratesheets:ingest"))])
async def pipeline(file: UploadFile) -> dict:
    """Parse one PDF and ingest the result in a single call."""
    if not _is_pdf(file):
        raise HTTPException(status_code=415, detail="only PDF rate sheets are supported")
    filename, content = await _read_upload(file)
    if not content:
        raise HTTPException(status_code=422, detail="uploaded file is empty")

    rate_sheet, parse_error = await _parse(filename, content)
    if parse_error:
        raise HTTPException(status_code=422, detail=parse_error)

    sheet = _validated(rate_sheet)
    # The connection is opened only after parsing, which can take minutes
    async with get_engine().begin() as conn:
        result = await _ingest(conn, sheet)

    return {
        "status": "success",
        "filename": filename,
        "name_inferred_from_filename": bool(rate_sheet["credit_union_info"].get("name_inferred_from_filename")),
        **result,
        "rate_sheet": sheet,
    }
