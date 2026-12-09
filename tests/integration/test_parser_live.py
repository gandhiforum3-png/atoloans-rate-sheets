"""
Live Claude call: parses a real rate sheet PDF. Costs an API call, so it only
runs when ANTHROPIC_API_KEY is set and RATE_SHEET_SAMPLE_PDF points at a PDF
(real lender rate sheets are kept out of git).
"""
import asyncio
import os
from pathlib import Path

import pytest

from app.core.config import get_settings

SAMPLE = os.getenv("RATE_SHEET_SAMPLE_PDF", "")

pytestmark = [
    pytest.mark.skipif(not get_settings().anthropic_api_key, reason="ANTHROPIC_API_KEY not set"),
    pytest.mark.skipif(not SAMPLE or not Path(SAMPLE).is_file(), reason="RATE_SHEET_SAMPLE_PDF not set"),
]


def test_parses_a_real_rate_sheet():
    from app.services.parser import parse_rate_sheet_pdf

    sheet = asyncio.run(parse_rate_sheet_pdf(Path(SAMPLE).read_bytes()))
    assert sheet.credit_union_info and sheet.credit_union_info.name
    assert sheet.loan_programs
