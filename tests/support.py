"""Constants and helpers shared by the test modules."""
import types

from app.models.rate_sheet import CreditUnionRateSheet

TEST_SERVICE_TOKEN = "test-service-token"
AUTH = {"X-Service-Token": TEST_SERVICE_TOKEN}
PDF = b"%PDF-1.4 fake"
SHEET = CreditUnionRateSheet.model_validate({
    "credit_union_info": {"name": "Test CU"},
    "loan_programs": [{
        "program_name": "New < 2 Years",
        "loan_tiers": [{"tier_name": "A+", "term_options": [{"term_in_months": 60, "rate": "5.25%"}]}],
    }],
})


def claude_message(stop_reason="tool_use", parsed=SHEET, tool_input=None):
    """A final message like the real one: thinking, then a record_rate_sheet tool call
    carrying `parsed` (a CreditUnionRateSheet) or a raw `tool_input` dict. parsed=None → no tool call."""
    content = [types.SimpleNamespace(type="thinking", thinking="")]
    if tool_input is None and parsed is not None:
        tool_input = parsed.model_dump(mode="json")
    if tool_input is not None:
        content.append(types.SimpleNamespace(type="tool_use", id="toolu_test", name="record_rate_sheet", input=tool_input))
    return types.SimpleNamespace(stop_reason=stop_reason, stop_details=None, content=content, id="msg_test")
