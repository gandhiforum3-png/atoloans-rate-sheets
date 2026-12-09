"""
Rate sheet PDF parser

Sends the rate sheet PDF straight to Claude, which fills in the
CreditUnionRateSheet schema through a tool call; the result is validated with
Pydantic here. No local PDF→markdown step.
"""

import base64
import json
import logging
from datetime import date

import anthropic
from pydantic import ValidationError

from app.core.config import get_settings
from app.models.rate_sheet import CreditUnionRateSheet

logger = logging.getLogger(__name__)

MODEL = "claude-opus-5"

SYSTEM_PROMPT = """
You are an expert financial document parser specializing in U.S. credit union and bank auto loan rate sheets.
Extract everything in the attached rate sheet into the `CreditUnionRateSheet` schema. Use null for anything truly missing.
Use ISO 8601 dates (YYYY-MM-DD).

credit_union_info:
- `name` is the single most important field in this entire document — it is the unique identifier for
  this institution downstream, so NEVER leave it null if there is any way to determine it. Search the
  ENTIRE document, not just the first page:
  - Document title / letterhead / header.
  - Footer text, page footers, copyright lines (e.g. "© 2025 ABC Credit Union").
  - Contact section, signature blocks, "Prepared by" lines.
  - Website URL or email domain (e.g. "ratesheet@abcfcu.org" or "www.abcfcu.org" implies "ABC FCU").
  - Disclaimers or membership eligibility text, which often restate the institution's name.
  - Common abbreviations like "CU", "FCU", "Credit Union", "Bank" attached to a proper noun.
  Only return null for `name` if the document truly contains no proper noun anywhere that could
  identify the institution (this should be extremely rare).
- effective_date, replaces_rate_sheet_date, address; contact phone, fax, email, website.
- Combine all buyer/funder/staff contact names + titles + phones into `contact_person`.
- Membership eligibility text; set `is_credit_union_member_required` if membership is required to get a loan.
- `membership_paths`: list EVERY eligibility path this credit union offers — most credit unions qualify
  members through more than one simultaneous path, so include all that apply:
  - "geographic_common_bond" — living, working, worshiping, or attending school in specific
    counties/cities/regions.
  - "employer_affinity" — employment with a specific employer or industry (e.g. state employees,
    healthcare workers).
  - "family_of_member" — immediate family of an existing member.
  - "association_partner_opt_in" — becoming eligible by joining a named partner
    association/foundation (e.g. "Financial Fitness Association", a community impact fund).
  - "open_to_all" — no common-bond restriction at all.
  - "other" — any eligibility path that doesn't fit the above.
- Branch locations if present.
- Cosigners: `is_cosigner_allowed`, `is_cosigner_same_address_required`, and all cosigner/borrower rules in `cosigner_requirement_guidelines`.
- Any stated max DTI in `maximum_debt_to_income_ratio`.
- All allowed regions/cities/counties in `out_region_list`; `accept_out_region_loans` per whether out-of-region borrowers are allowed.

rate_policy:
- base_discount: rate floor / base rate / base discount text (e.g. "4.99% floor").
- available_discounts (autopay, EV, direct deposit, membership, ...) and available_rate_adjustments
  (LTV add-ons, long-term premiums, mileage adjustments, ...): description, value (e.g. "0.25%"),
  value_type ("percentage" or "fixed_amount"), conditions.
- fees (dealer flat, SMART fee, backend service fees, ...): type, value, value_type, description.
- donations_or_benefits: community donations, member rewards, or similar.

loan_programs — one entry per distinct program group (e.g. "New Auto < 2 Years", "Used Auto 2019-2022", "2023+"):
- program_name as it appears; vehicle_type "New" or "Used"; model_year_range as raw text.
- min_model_year / max_model_year: explicit ranges map directly ("2019-2022" → 2019, 2022). For age-based ranges
  use CURRENT_YEAR: "< 2 Years" → min = CURRENT_YEAR - 1, max = CURRENT_YEAR; "3-6 Years" → min = CURRENT_YEAR - 6,
  max = CURRENT_YEAR - 3; "10+ Years" → max = CURRENT_YEAR - 10, min null.
- mileage_limit; ltv_details (base_ltv, max_ltv, notes).
- loan_tiers: one per credit tier (Platinum, Gold, "740+", No Score, Re-Start, 2nd Chance, ...). credit_score_range as
  printed; min/max_credit_score with 850 as max for open-ended top tiers and 0 as min for open-ended bottom tiers.
- term_options: every term row (36, 48, 60, 72, 84, 96 months...) with term_in_months, min/max_loan_amount as integer
  dollars, rate as printed (e.g. "4.99%"), and conditions such as "up to 125% LTV" or "EV only".
- Preserve every program, tier, and term. Never merge data across age ranges or vehicle types.

guidelines: income_requirements, debt_ratio_limits (DTI/PTI), vehicle_restrictions (salvage, commercial, branded titles,
mileage caps), proof_of_income_rules, underwriting_rules (repossession/bankruptcy, open autos, time since derogatory
events), credit_bureau_used (e.g. "Experian FICO 8"), documentation_required, notes.

special_programs:
- first_time_buyer: set is_first_time_buyer_participant if such a program exists; description, max_amount, max_term,
  ltv, fico_pricing, requirements; bullet rules in first_time_buyer_guideline.
- sub_prime (Re-Start / 2nd Chance / non-prime): description, fico_limit, max_amount, max_term, ltv,
  income_proof_required, auto_history_requirement.

participation_and_funding: dealer_participation (percentage, minimum, maximum, conditions); chargeback_policy;
funding (method, contact_email, contact_phone, hours, address); lien_holder_info (name, mailing_address,
physical_address, insurance_address, electronic_lien_code).

additional_details: disclaimers, rate_change_policy, eligibility_notes, other_comments.
""".strip()


# The schema is far past structured outputs' grammar limits (24 optional / 16 nullable
# fields per request; this one has well over 100), so it can't go in output_config.format:
# the API rejects it with "compiled grammar is too large". It goes in as a regular,
# non-strict tool instead, and the input is validated against the Pydantic model here.
TOOL_NAME = "record_rate_sheet"
_SHEET_FIELDS = set(CreditUnionRateSheet.model_fields)
# Required at the top level of the tool schema (not in the Pydantic model, where the
# fallback-name logic and partial ingests need them optional): steers Claude to put the
# sections at the top level instead of wrapping the whole sheet in one key.
_TOOL_SCHEMA = CreditUnionRateSheet.model_json_schema() | {"required": ["credit_union_info", "loan_programs"]}
RATE_SHEET_TOOL = {
    "name": TOOL_NAME,
    "description": "Record every field extracted from the rate sheet. Call this exactly once with the complete result.",
    # Stream the (large) tool input as it is generated; validated below, since the
    # server no longer does with this on
    "eager_input_streaming": True,
    "input_schema": _TOOL_SCHEMA,
}
TOOL_INSTRUCTION = (
    f"\n\nRecord the result by calling the `{TOOL_NAME}` tool exactly once with the complete "
    "CreditUnionRateSheet. Do not write the result as text."
)


# Without the grammar constraint Claude occasionally leaves a section out or misplaces it.
# A response that fails validation (or has no rates at all) is sent back once with the
# problem, as a tool error in the same conversation, before giving up.
MAX_ATTEMPTS = 2


class _Unusable(Exception):
    """A response worth one correction round: .feedback goes to Claude, .public to the caller."""

    def __init__(self, public: str, feedback: str):
        super().__init__(public)
        self.public = public
        self.feedback = feedback


def _json_object(value):
    """value itself if it is a dict, the decoded object if it is a JSON-object string, else None."""
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value.lstrip().startswith("{"):
        try:
            decoded = json.loads(value)
        except ValueError:
            return None
        return decoded if isinstance(decoded, dict) else None
    return None


def _unwrap(tool_input):
    """Undo the ways a non-strict tool call drifts from the schema without losing data:
    the whole sheet stringified, or wrapped under a single made-up key such as
    {"input": "{...}"} / {"record_rate_sheet": {...}}, or a top-level section sent as a
    JSON string. Anything else is returned unchanged for validation to judge."""
    sheet = _json_object(tool_input)
    if sheet is None:
        return tool_input
    if len(sheet) == 1 and not (set(sheet) & _SHEET_FIELDS):
        inner = _json_object(next(iter(sheet.values())))
        if inner is not None and set(inner) & _SHEET_FIELDS:
            sheet = inner
    return {key: _decoded_section(value) if key in _SHEET_FIELDS else value for key, value in sheet.items()}


def _decoded_section(value):
    """A section sent as a JSON string ("[{...}]" / "{...}") decoded; anything else unchanged."""
    if isinstance(value, str) and value.lstrip()[:1] in ("{", "["):
        try:
            return json.loads(value)
        except ValueError:
            pass
    return value


def _check(message) -> tuple[object, CreditUnionRateSheet]:
    """Return (tool_use block, validated sheet) or raise _Unusable."""
    block = next((b for b in message.content if b.type == "tool_use" and b.name == TOOL_NAME), None)
    if block is None:
        raise _Unusable(
            "Claude returned no structured rate sheet",
            f"You did not call `{TOOL_NAME}`. Call it now with the complete rate sheet.",
        )
    try:
        sheet = CreditUnionRateSheet.model_validate(_unwrap(block.input))
    except ValidationError as exc:
        problems = "; ".join(f"{'.'.join(map(str, e['loc']))}: {e['msg']}" for e in exc.errors()[:10])
        raise _Unusable(
            "Claude's rate sheet did not match the schema",
            f"The input did not match the schema ({problems}). Call `{TOOL_NAME}` again with the complete, corrected rate sheet.",
        ) from exc
    has_rates = any(
        term.rate
        for program in sheet.loan_programs or []
        for tier in program.loan_tiers or []
        for term in tier.term_options or []
    )
    if not has_rates:
        # Shape only (key names and types), never contents
        logger.warning(
            "Rate sheet has no rates; tool input shape: %s",
            {k: type(v).__name__ for k, v in block.input.items()} if isinstance(block.input, dict) else type(block.input).__name__,
        )
        raise _Unusable(
            "no loan programs with rates were found in the rate sheet",
            "loan_programs is missing or has no term_options with rates, but `loan_programs` (programs → "
            "loan_tiers → term_options) is the core of every rate sheet. Re-read the document and call "
            f"`{TOOL_NAME}` again with every program, tier and term it contains.",
        )
    return block, sheet


async def _stream_once(client, messages: list) -> object:
    try:
        # Streaming: a full rate sheet (programs × tiers × terms) can run to tens of thousands of output tokens.
        async with client.beta.messages.stream(
            model=MODEL,
            max_tokens=64000,
            thinking={"type": "adaptive"},
            output_config={"effort": "high"},
            betas=["server-side-fallback-2026-07-01"],
            fallbacks="default",
            system=SYSTEM_PROMPT + TOOL_INSTRUCTION,
            tools=[RATE_SHEET_TOOL],
            messages=messages,
        ) as stream:
            return await stream.get_final_message()
    except ValueError as exc:
        # Raised by the SDK while streaming when the tool input isn't parseable JSON
        logger.warning("Unparseable rate sheet tool input: %s", exc)
        raise _Unusable("Claude returned a rate sheet that was not valid JSON", "") from exc


async def parse_rate_sheet_pdf(pdf_bytes: bytes, current_year: int | None = None) -> CreditUnionRateSheet:
    """Parse a rate sheet PDF into a CreditUnionRateSheet. Raises ValueError (with a user-safe
    message) for an unusable response, and the SDK's errors for API failures."""
    api_key = get_settings().anthropic_api_key
    if not api_key:
        raise ValueError("ANTHROPIC_API_KEY is not set. Add it to your .env file: ANTHROPIC_API_KEY=sk-ant-...")

    client = anthropic.AsyncAnthropic(api_key=api_key)
    first_turn = {
        "role": "user",
        "content": [
            {
                "type": "document",
                "source": {
                    "type": "base64",
                    "media_type": "application/pdf",
                    "data": base64.standard_b64encode(pdf_bytes).decode(),
                },
                # A correction round re-sends the PDF: read it from cache instead
                "cache_control": {"type": "ephemeral"},
            },
            {"type": "text", "text": f"CURRENT_YEAR = {current_year or date.today().year}"},
        ],
    }
    messages = [first_turn]

    for attempt in range(1, MAX_ATTEMPTS + 1):
        request_id = None
        try:
            message = await _stream_once(client, messages)
            # Streamed messages may not carry the SDK's _request_id; the message id identifies the call too
            request_id = getattr(message, "_request_id", None) or getattr(message, "id", None)
            if message.stop_reason == "refusal":
                category = message.stop_details.category if message.stop_details else None
                raise ValueError(f"Claude declined to parse the rate sheet (category: {category}, request {request_id})")
            if message.stop_reason == "max_tokens":
                raise ValueError(f"Rate sheet output was truncated at max_tokens (request {request_id})")
            _, sheet = _check(message)
        except _Unusable as exc:
            logger.warning("Rate sheet attempt %d/%d unusable (request %s): %s", attempt, MAX_ATTEMPTS, request_id, exc.public)
            if attempt == MAX_ATTEMPTS:
                raise ValueError(f"{exc.public} (request {request_id})" if request_id else exc.public) from exc
            if not exc.feedback:
                messages = [first_turn]  # nothing usable to answer: start over
                continue
            block = next((b for b in message.content if b.type == "tool_use" and b.name == TOOL_NAME), None)
            messages = messages + [
                {"role": "assistant", "content": message.content},
                {"role": "user", "content": [
                    {"type": "tool_result", "tool_use_id": block.id, "is_error": True, "content": exc.feedback}
                    if block is not None else {"type": "text", "text": exc.feedback},
                ]},
            ]
            continue

        logger.info(
            "Parsed rate sheet for %s: %d loan programs (attempt %d, request %s)",
            sheet.credit_union_info.name if sheet.credit_union_info else None,
            len(sheet.loan_programs or []),
            attempt,
            request_id,
        )
        return sheet
