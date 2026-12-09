"""POST /rate-sheets/ingest with the DB write replaced (see fake_ingest)."""
from fastapi.testclient import TestClient

from app.main import app
from support import AUTH

client = TestClient(app)


def test_valid_sheet_is_ingested(fake_ingest):
    resp = client.post("/rate-sheets/ingest", json={"credit_union_info": {"name": "Test CU"}}, headers=AUTH)
    assert resp.status_code == 200
    assert resp.json() == {"status": "success", "bank_id": 42, "rate_policy_items_count": 3, "loan_program_items_count": 7}
    assert fake_ingest[0]["credit_union_info"]["name"] == "Test CU"


def test_unknown_fields_never_reach_the_database(fake_ingest):
    client.post("/rate-sheets/ingest", json={"credit_union_info": {"name": "Test CU", "evil": 1}, "extra": 2}, headers=AUTH)
    assert "extra" not in fake_ingest[0]
    assert "evil" not in fake_ingest[0]["credit_union_info"]


def test_payload_that_is_not_a_rate_sheet_is_rejected(fake_ingest):
    resp = client.post("/rate-sheets/ingest", json={"loan_programs": "not-a-list"}, headers=AUTH)
    assert resp.status_code == 422
    assert not fake_ingest


def test_body_that_is_not_json_is_rejected(fake_ingest):
    resp = client.post("/rate-sheets/ingest", content=b"nope", headers={**AUTH, "Content-Type": "application/json"})
    assert resp.status_code == 422


def test_missing_name_is_a_client_error(fake_ingest, monkeypatch):
    from app.api import rate_sheets

    async def _no_name(_conn, _sheet):
        raise ValueError("Bank name is required for upsert")

    monkeypatch.setattr(rate_sheets, "ingest_rate_sheet", _no_name)
    resp = client.post("/rate-sheets/ingest", json={"credit_union_info": {}}, headers=AUTH)
    assert resp.status_code == 422
    assert "name" in resp.json()["detail"]


def test_database_failure_is_a_500_without_details(fake_ingest, monkeypatch):
    from app.api import rate_sheets

    async def _boom(_conn, _sheet):
        raise RuntimeError("connection reset with secret details")

    monkeypatch.setattr(rate_sheets, "ingest_rate_sheet", _boom)
    resp = client.post("/rate-sheets/ingest", json={"credit_union_info": {"name": "X"}}, headers=AUTH)
    assert resp.status_code == 500
    assert resp.json() == {"detail": "database upsert failed"}
