"""
/rate-sheets/ingest against the real database: rows land in bank_info,
rate_policy_items and loan_program_items, re-ingesting updates in place, and
new lenders start out pending. Cleans up after itself.
"""
import asyncio
import uuid

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine
from sqlalchemy.pool import NullPool

import app.db as db
from app.main import app
from support import AUTH

pytestmark = pytest.mark.usefixtures("require_db")

NAME = f"ZZ Integration Test CU {uuid.uuid4().hex[:8]}"


def _sheet(rate="5.25%"):
    return {
        "credit_union_info": {
            "name": NAME,
            "effective_date": "2026-12-01",
            "maximum_debt_to_income_ratio": "45%",
            "accept_out_region_loans": False,
            "out_region_list": ["Alameda", "Orange County"],
        },
        "rate_policy": {
            "available_discounts": [{"description": "Autopay", "value": "0.25%", "value_type": "percentage"}],
            "fees": [{"type": "Dealer flat", "value": "$100", "value_type": "fixed_amount"}],
        },
        "loan_programs": [{
            "program_name": "Used 2019-2022",
            "vehicle_type": "Used",
            "min_model_year": 2019,
            "max_model_year": 2022,
            "loan_tiers": [{
                "tier_name": "A+",
                "min_credit_score": 740,
                "max_credit_score": 850,
                "term_options": [
                    {"term_in_months": 60, "min_loan_amount": 5000, "max_loan_amount": 80000, "rate": rate},
                    {"term_in_months": 72, "min_loan_amount": 5000, "max_loan_amount": 80000, "rate": "5.75%"},
                ],
            }],
        }],
    }


def _engine():
    # NullPool: TestClient and asyncio.run each use their own event loop, and a
    # pooled asyncpg connection can't move between loops
    return create_async_engine(db.get_database_url(), poolclass=NullPool)


def _query(sql, **params):
    async def run():
        engine = _engine()
        try:
            async with engine.begin() as conn:
                result = await conn.execute(text(sql), params)
                return result.mappings().all() if result.returns_rows else None
        finally:
            await engine.dispose()

    return asyncio.run(run())


@pytest.fixture
def client(monkeypatch):
    monkeypatch.setattr(db, "_engine", _engine())
    yield TestClient(app)
    _query("DELETE FROM loan_program_items WHERE bank_id IN (SELECT bank_id FROM bank_info WHERE name = :n)", n=NAME)
    _query("DELETE FROM rate_policy_items WHERE bank_id IN (SELECT bank_id FROM bank_info WHERE name = :n)", n=NAME)
    _query("DELETE FROM bank_info WHERE name = :n", n=NAME)


def test_ingest_writes_all_three_tables_and_upserts_in_place(client):
    first = client.post("/rate-sheets/ingest", json=_sheet(), headers=AUTH)
    assert first.status_code == 200, first.text
    body = first.json()
    assert body["rate_policy_items_count"] == 2
    assert body["loan_program_items_count"] == 4  # 1 program + 1 tier + 2 terms
    bank_id = body["bank_id"]

    bank = _query("SELECT * FROM bank_info WHERE bank_id = :b", b=bank_id)[0]
    assert bank["name"] == NAME
    assert bank["approval_status"] == "pending"  # dealers' new lenders wait for an admin
    assert bank["out_region_list"] == ["Alameda", "Orange County"]
    assert float(bank["maximum_debt_to_income_ratio_value"]) == 45.0

    terms = _query(
        "SELECT term_in_months, rate, rate_value FROM loan_program_items "
        "WHERE bank_id = :b AND item_type = 'term' ORDER BY term_in_months", b=bank_id,
    )
    assert [(t["term_in_months"], t["rate"]) for t in terms] == [(60, "5.25%"), (72, "5.75%")]
    assert float(terms[0]["rate_value"]) == 5.25

    # Same lender again with a new rate: same bank_id, rows updated, nothing duplicated
    second = client.post("/rate-sheets/ingest", json=_sheet(rate="4.99%"), headers=AUTH).json()
    assert second["bank_id"] == bank_id
    rows = _query("SELECT item_type, count(*) AS n FROM loan_program_items WHERE bank_id = :b GROUP BY item_type", b=bank_id)
    assert {r["item_type"]: r["n"] for r in rows} == {"program": 1, "tier": 1, "term": 2}
    rate = _query("SELECT rate FROM loan_program_items WHERE bank_id = :b AND term_in_months = 60", b=bank_id)
    assert rate[0]["rate"] == "4.99%"
