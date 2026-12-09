"""POST /rate-sheets/pipeline: parse (stubbed Claude) then ingest (stubbed DB)."""
from fastapi.testclient import TestClient

from app.main import app
from support import AUTH, PDF, claude_message

client = TestClient(app)


def _post(name="cu.pdf", content=PDF, content_type="application/pdf"):
    return client.post("/rate-sheets/pipeline", files={"file": (name, content, content_type)}, headers=AUTH)


def test_pdf_is_parsed_and_ingested(stub_claude, fake_ingest):
    resp = _post()
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["bank_id"] == 42 and body["loan_program_items_count"] == 7
    assert body["filename"] == "cu.pdf" and body["name_inferred_from_filename"] is False
    assert body["rate_sheet"]["credit_union_info"]["name"] == "Test CU"
    assert fake_ingest == [body["rate_sheet"]]


def test_parse_failure_is_reported_and_nothing_is_ingested(stub_claude, fake_ingest):
    set_message, _ = stub_claude
    set_message(claude_message("refusal"))
    resp = _post()
    assert resp.status_code == 422
    assert "declined" in resp.json()["detail"]
    assert not fake_ingest


def test_non_pdf_is_rejected(stub_claude, fake_ingest):
    _, sent = stub_claude
    assert _post("x.txt", b"hi", "text/plain").status_code == 415
    assert not sent["calls"] and not fake_ingest


def test_empty_file_is_rejected(stub_claude, fake_ingest):
    assert _post(content=b"").status_code == 422
