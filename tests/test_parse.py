"""POST /rate-sheets/parse with a stubbed Claude client — no network, no API key needed."""
import base64
import json

import pytest
from fastapi.testclient import TestClient

from app.core.config import get_settings
from app.main import app
from app.models.rate_sheet import CreditUnionRateSheet
from support import AUTH, PDF, SHEET, claude_message

client = TestClient(app)


def _upload(name="cu.pdf", content=PDF, content_type="application/pdf", **data):
    response = client.post("/rate-sheets/parse", files={"file": (name, content, content_type)}, data=data, headers=AUTH)
    assert response.status_code == 200, response.text
    return response.json()


def test_pdf_goes_to_claude_as_document_and_returns_rate_sheet(stub_claude):
    _, sent = stub_claude
    body = _upload()

    assert body["files"] == [{"filename": "cu.pdf", "parse_error": None, "rate_sheet": SHEET.model_dump()}]
    assert sent["model"] == "claude-opus-5"
    # Sent as a regular (non-strict) tool: the schema is too big for strict structured output
    [tool] = sent["tools"]
    assert tool["name"] == "record_rate_sheet" and "strict" not in tool
    assert tool["input_schema"]["properties"] == CreditUnionRateSheet.model_json_schema()["properties"]
    assert "output_format" not in sent and "format" not in sent["output_config"]
    assert sent["fallbacks"] == "default"
    document, year = sent["messages"][0]["content"]
    assert document["type"] == "document" and base64.b64decode(document["source"]["data"]) == PDF
    assert document["cache_control"] == {"type": "ephemeral"}  # a correction round reads it from cache
    assert len(sent["calls"]) == 1
    assert year["text"].startswith("CURRENT_YEAR = ")


def test_other_form_fields_are_echoed(stub_claude):
    assert _upload(note="hello")["fields"] == {"note": ["hello"]}


@pytest.mark.parametrize(
    "message, expected_error, calls",
    [
        # Not worth a correction round: fail straight away
        (claude_message("refusal"), "declined", 1),
        (claude_message("max_tokens"), "truncated", 1),
        # Correctable, but still wrong after the correction round
        (claude_message("end_turn", parsed=None), "no structured", 2),
        (claude_message(tool_input={"loan_programs": "not-a-list"}), "did not match the schema", 2),
        (claude_message(tool_input={"credit_union_info": {"name": "X"}}), "no loan programs", 2),
        (ValueError("Unable to parse tool parameter JSON"), "not valid JSON", 2),
    ],
)
def test_unusable_responses_become_parse_errors(stub_claude, message, expected_error, calls):
    set_message, sent = stub_claude
    set_message(message)
    result = _upload()["files"][0]

    assert result["rate_sheet"] is None
    assert expected_error in result["parse_error"]
    assert len(sent["calls"]) == calls


def test_schema_problem_is_sent_back_as_a_tool_error_and_fixed(stub_claude):
    set_message, sent = stub_claude
    bad = claude_message(tool_input={"credit_union_info": {"name": "Test CU"}, "loan_programs": "not-a-list"})
    set_message([bad, claude_message()])

    assert _upload()["files"][0]["rate_sheet"] == SHEET.model_dump()
    first, second = sent["calls"]
    assert len(first) == 1 and len(second) == 3
    assert second[1] == {"role": "assistant", "content": bad.content}  # thinking + tool_use, unchanged
    [result] = second[2]["content"]
    assert result["type"] == "tool_result" and result["tool_use_id"] == "toolu_test" and result["is_error"]
    assert "loan_programs" in result["content"]


def test_missing_rates_get_one_correction_round(stub_claude):
    set_message, sent = stub_claude
    set_message([claude_message(tool_input={"credit_union_info": {"name": "Test CU"}, "loan_programs": []}), claude_message()])
    assert _upload()["files"][0]["parse_error"] is None
    assert "term_options" in sent["calls"][1][2]["content"][0]["content"]


def test_no_tool_call_is_answered_with_a_text_nudge(stub_claude):
    set_message, sent = stub_claude
    set_message([claude_message("end_turn", parsed=None), claude_message()])
    assert _upload()["files"][0]["parse_error"] is None
    assert sent["calls"][1][2]["content"][0]["type"] == "text"


def test_unparseable_json_starts_over(stub_claude):
    set_message, sent = stub_claude
    set_message([ValueError("Unable to parse tool parameter JSON"), claude_message()])
    assert _upload()["files"][0]["parse_error"] is None
    assert len(sent["calls"][1]) == 1  # fresh request, nothing to answer


def test_missing_api_key_is_a_parse_error(monkeypatch):
    monkeypatch.setattr(get_settings(), "anthropic_api_key", "")
    assert "ANTHROPIC_API_KEY" in _upload()["files"][0]["parse_error"]


def test_missing_name_falls_back_to_filename(stub_claude):
    set_message, _ = stub_claude
    nameless = SHEET.model_dump(mode="json") | {"credit_union_info": {"name": None}}
    set_message(claude_message(tool_input=nameless))
    info = _upload("20260603_232923_SF_FIRE_CU.pdf")["files"][0]["rate_sheet"]["credit_union_info"]
    assert info["name"] == "SF FIRE CU"
    assert info["name_inferred_from_filename"] is True


def test_non_pdf_is_not_sent(stub_claude):
    _, sent = stub_claude
    assert _upload("x.txt", b"hi", "text/plain")["files"] == [{"filename": "x.txt", "parse_error": None, "rate_sheet": None}]
    assert not sent["calls"]


def test_oversized_upload_is_rejected(stub_claude, monkeypatch):
    monkeypatch.setattr(get_settings(), "max_rate_sheet_bytes", 4)
    resp = client.post("/rate-sheets/parse", files={"file": ("cu.pdf", PDF, "application/pdf")}, headers=AUTH)
    assert resp.status_code == 413


def test_non_multipart_is_rejected():
    assert client.post("/rate-sheets/parse", json={}, headers=AUTH).status_code == 415


def test_urlencoded_form_has_fields_but_no_files():
    resp = client.post("/rate-sheets/parse", data={"note": "hi"}, headers=AUTH)
    assert resp.json() == {"status": "ok", "fields": {"note": ["hi"]}, "files": []}


@pytest.mark.parametrize(
    "wrap",
    [
        lambda sheet: {"input": json.dumps(sheet)},               # whole sheet stringified under a made-up key
        lambda sheet: {"record_rate_sheet": sheet},               # wrapped as an object
        lambda sheet: json.dumps(sheet),                          # the input itself a string
        lambda sheet: sheet | {"loan_programs": json.dumps(sheet["loan_programs"])},  # one section stringified
    ],
)
def test_drifted_tool_input_is_unwrapped_without_a_retry(stub_claude, wrap):
    set_message, sent = stub_claude
    set_message(claude_message(tool_input=wrap(SHEET.model_dump(mode="json"))))
    assert _upload()["files"][0]["rate_sheet"] == SHEET.model_dump()
    assert len(sent["calls"]) == 1


def test_tool_schema_requires_the_core_sections(stub_claude):
    _, sent = stub_claude
    _upload()
    assert sent["tools"][0]["input_schema"]["required"] == ["credit_union_info", "loan_programs"]
